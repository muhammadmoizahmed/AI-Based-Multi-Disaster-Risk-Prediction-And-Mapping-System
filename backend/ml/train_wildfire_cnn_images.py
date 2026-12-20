"""Train the DisasterGuard wildfire CNN on before/after satellite images.

Task
----
Binary image classification over the 256x256 satellite patches in
``datasets/wildfire/images``:
    label 0 -> ``before`` folder  (pre-fire patch)
    label 1 -> ``after`` folder   (post-fire / burn-scar patch)

The model is a small CNN (4 conv blocks + global average pooling) trained on
96x96 patches by default (override with ``--img-size``). Labels come from the
folder names. Splits are chronological date blocks built by
``wildfire_images.py`` so tiles from the same fire day never leak across
train/validation/test.

Resumable training
------------------
Outputs go to ``backend/ml/artifacts/wildfire_cnn/<run-name>/`` (default run
name ``cnn_<img-size>``). After every epoch the script writes:
    ``last_model.keras``   - full model + optimizer state for resuming
    ``session_state.json`` - epoch, LR, counters and full history
If training is interrupted (Ctrl+C, crash, shutdown), rerun the exact same
command and it continues from the next epoch. Pass ``--fresh`` to discard the
session and start over. When the epoch loop ends (done or early-stopped), the
best validation-AUC model is evaluated on the held-out test split and
``evaluation_metrics.json`` + ``model_metadata.json`` are written.

Usage (PowerShell, from the repo root)
--------------------------------------
    pip install -r backend/ml/requirements_wildfire.txt
    python backend/ml/train_wildfire_cnn_images.py
    python backend/ml/train_wildfire_cnn_images.py --img-size 64 --epochs 20
    python backend/ml/train_wildfire_cnn_images.py --fresh        # restart session

The first run resizes and caches ~100k images once (that step is resumable too).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

try:
    from .wildfire_images import (
        DEFAULT_ARTIFACT_DIR,
        DEFAULT_CHUNK_SIZE,
        DEFAULT_IMAGES_ROOT,
        DEFAULT_IMG_SIZE,
        DEFAULT_TEST_FRACTION,
        DEFAULT_VAL_FRACTION,
        DEFAULT_WORKERS,
        build_cache,
        load_cache,
    )
except ImportError:  # running as a plain script
    from wildfire_images import (
        DEFAULT_ARTIFACT_DIR,
        DEFAULT_CHUNK_SIZE,
        DEFAULT_IMAGES_ROOT,
        DEFAULT_IMG_SIZE,
        DEFAULT_TEST_FRACTION,
        DEFAULT_VAL_FRACTION,
        DEFAULT_WORKERS,
        build_cache,
        load_cache,
    )

SEED = 42
ARCHITECTURE = "wildfire_cnn_v1"
DEFAULT_EPOCHS = 20
DEFAULT_BATCH_SIZE = 64
DEFAULT_LEARNING_RATE = 1e-3
MIN_LR = 1e-5
LR_PATIENCE = 2
LR_FACTOR = 0.5
DEFAULT_EARLY_STOP_PATIENCE = 6
MIN_DELTA = 1e-4
THRESHOLD = 0.5


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _require_tf():
    try:
        import tensorflow as tf
    except ImportError as exc:
        raise SystemExit(
            "TensorFlow is not installed. Run: "
            "pip install -r backend/ml/requirements_wildfire.txt"
        ) from exc
    return tf


def _configure_gpu(tf) -> None:
    try:
        for gpu in tf.config.list_physical_devices("GPU"):
            tf.config.experimental.set_memory_growth(gpu, True)
    except Exception:
        pass  # optional; CPU training works without it


def _config_fingerprint(config: dict[str, Any]) -> str:
    payload = json.dumps(config, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _atomic_save_model(tf, model, path: Path) -> None:
    """Save a .keras model via a temp file so a crash cannot corrupt the checkpoint."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".tmp" + path.suffix)
    try:
        model.save(str(tmp))
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _set_learning_rate(model, learning_rate: float) -> None:
    optimizer = model.optimizer
    try:
        optimizer.learning_rate.assign(learning_rate)
    except AttributeError:
        try:
            optimizer.lr.assign(learning_rate)
        except AttributeError:
            pass


def build_model(tf, img_size: int, learning_rate: float):
    """Small CNN for before/after satellite patch classification.

    Input: float32 RGB pixels in [0, 255] of shape (img_size, img_size, 3).
    The Rescaling layer normalises to [0, 1]; augmentation layers are only
    active while ``training=True`` (so evaluation/inference are deterministic).
    Output: sigmoid probability of label 1 ("after" / post-fire patch).
    """
    layers = tf.keras.layers
    inputs = tf.keras.Input(shape=(img_size, img_size, 3), dtype="float32", name="image_0_255")
    x = layers.Rescaling(1.0 / 255.0, name="rescale")(inputs)
    x = layers.RandomFlip("horizontal_and_vertical", name="aug_flip")(x)
    x = layers.RandomRotation(0.03, fill_mode="reflect", name="aug_rotate")(x)
    x = layers.RandomZoom(0.1, fill_mode="reflect", name="aug_zoom")(x)

    def conv_block(tensor, filters: int, name: str):
        tensor = layers.Conv2D(filters, 3, padding="same", use_bias=False, name=f"{name}_conv")(tensor)
        tensor = layers.BatchNormalization(name=f"{name}_bn")(tensor)
        tensor = layers.Activation("relu", name=f"{name}_relu")(tensor)
        return layers.MaxPooling2D(pool_size=2, name=f"{name}_pool")(tensor)

    x = conv_block(x, 32, "block1")
    x = conv_block(x, 64, "block2")
    x = conv_block(x, 128, "block3")
    x = conv_block(x, 128, "block4")
    x = layers.GlobalAveragePooling2D(name="gap")(x)
    x = layers.Dropout(0.3, name="drop1")(x)
    x = layers.Dense(64, activation="relu", name="fc")(x)
    x = layers.Dropout(0.2, name="drop2")(x)
    outputs = layers.Dense(1, activation="sigmoid", name="post_fire_probability")(x)
    model = tf.keras.Model(inputs=inputs, outputs=outputs, name=ARCHITECTURE)
    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=learning_rate),
        loss=tf.keras.losses.BinaryCrossentropy(),
        metrics=[
            tf.keras.metrics.BinaryAccuracy(name="accuracy"),
            tf.keras.metrics.AUC(name="auc"),
            tf.keras.metrics.Precision(name="precision"),
            tf.keras.metrics.Recall(name="recall"),
        ],
    )
    return model


def _make_dataset(
    tf,
    images,
    labels,
    indices,
    batch_size: int,
    img_size: int,
    *,
    shuffle: bool,
    seed: int,
    drop_remainder: bool,
):
    """tf.data pipeline reading uint8 batches from the memmapped image cache.

    Yields float32 pixel tensors in [0, 255] (the model rescales internally)
    and float32 labels shaped (batch, 1). Shuffling is done over row indices in
    Python so the memmap is never copied into RAM as a whole.
    """
    index_array = np.asarray(indices, dtype=np.int64)
    if index_array.size == 0:
        raise ValueError("Cannot build a dataset from an empty index list.")

    def generator():
        order = index_array.copy()
        if shuffle:
            rng = np.random.default_rng(seed)
            rng.shuffle(order)
        for start in range(0, len(order), batch_size):
            batch_indices = order[start : start + batch_size]
            if drop_remainder and len(batch_indices) < batch_size:
                continue
            batch_x = np.asarray(images[batch_indices], dtype=np.float32)
            batch_y = np.asarray(labels[batch_indices], dtype=np.float32).reshape(-1, 1)
            yield batch_x, batch_y

    dataset = tf.data.Dataset.from_generator(
        generator,
        output_signature=(
            tf.TensorSpec(shape=(None, img_size, img_size, 3), dtype=tf.float32),
            tf.TensorSpec(shape=(None, 1), dtype=tf.float32),
        ),
    )
    return dataset.prefetch(tf.data.AUTOTUNE)


def _evaluate_test(
    tf,
    model,
    images,
    labels,
    test_indices,
    batch_size: int,
    img_size: int,
    run_dir: Path,
) -> dict[str, Any]:
    """Predict the held-out test split and return metric dict (also saves predictions)."""
    test_ds = _make_dataset(
        tf,
        images,
        labels,
        test_indices,
        batch_size,
        img_size,
        shuffle=False,
        seed=SEED,
        drop_remainder=False,
    )
    probabilities = np.asarray(model.predict(test_ds, verbose=2), dtype=np.float64).reshape(-1)
    y_true = np.asarray(labels[test_indices], dtype=np.int64).reshape(-1)
    if probabilities.shape[0] != y_true.shape[0]:
        raise RuntimeError(
            f"Prediction count {probabilities.shape[0]} != test rows {y_true.shape[0]}"
        )
    y_pred = (probabilities >= THRESHOLD).astype(np.int64)

    try:
        from sklearn.metrics import (
            accuracy_score,
            average_precision_score,
            confusion_matrix,
            f1_score,
            precision_score,
            recall_score,
            roc_auc_score,
        )
    except ImportError as exc:
        raise SystemExit(
            "scikit-learn is required for evaluation metrics. Run: "
            "pip install -r backend/ml/requirements_wildfire.txt"
        ) from exc

    cm = confusion_matrix(y_true, y_pred, labels=[0, 1])
    tn, fp, fn, tp = (int(value) for value in cm.ravel())
    metrics: dict[str, float | None] = {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "precision": float(precision_score(y_true, y_pred, zero_division=0)),
        "recall": float(recall_score(y_true, y_pred, zero_division=0)),
        "f1": float(f1_score(y_true, y_pred, zero_division=0)),
    }
    try:
        metrics["roc_auc"] = float(roc_auc_score(y_true, probabilities))
        metrics["pr_auc"] = float(average_precision_score(y_true, probabilities))
    except ValueError:
        metrics["roc_auc"] = None
        metrics["pr_auc"] = None

    np.savez_compressed(
        run_dir / "test_predictions.npz",
        probabilities=probabilities.astype(np.float32),
        labels=y_true.astype(np.uint8),
        test_row_indices=np.asarray(test_indices, dtype=np.int64),
    )
    return {
        "threshold": float(THRESHOLD),
        "rows": int(y_true.shape[0]),
        "positives": int(y_true.sum()),
        "negatives": int(y_true.shape[0] - y_true.sum()),
        "metrics": metrics,
        "confusion_matrix": cm.tolist(),
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "tp": tp,
    }


def run_training(args: argparse.Namespace) -> int:
    # ----- Validate arguments -----
    if args.img_size < 32 or args.img_size % 16 != 0:
        raise SystemExit("--img-size must be >= 32 and a multiple of 16 (four 2x pooling layers).")
    if args.epochs < 1:
        raise SystemExit("--epochs must be >= 1.")
    if args.batch_size < 2:
        raise SystemExit("--batch-size must be >= 2.")
    if args.learning_rate <= 0:
        raise SystemExit("--learning-rate must be > 0.")
    if args.early_stop_patience < 1:
        raise SystemExit("--early-stop-patience must be >= 1.")
    if (
        not (0.0 < args.val_fraction < 1.0)
        or not (0.0 < args.test_fraction < 1.0)
        or args.val_fraction + args.test_fraction >= 1.0
    ):
        raise SystemExit("--val-fraction and --test-fraction must be in (0, 1) and sum to < 1.")

    images_root = Path(args.images_root).resolve()
    artifact_root = Path(args.artifact_dir).resolve()
    artifact_root.mkdir(parents=True, exist_ok=True)
    cache_dir = artifact_root / f"cache_{args.img_size}"

    cache_info = build_cache(
        images_root=images_root,
        cache_dir=cache_dir,
        img_size=args.img_size,
        workers=args.workers,
        chunk_size=args.chunk_size,
        force=args.rebuild_cache,
        val_fraction=args.val_fraction,
        test_fraction=args.test_fraction,
    )
    if args.build_cache_only:
        print(
            f"Cache ready: {cache_info['row_count']} images "
            f"({cache_info.get('invalid_count', 0)} unreadable)."
        )
        return 0

    run_name = args.run_name or f"cnn_{args.img_size}"
    if not run_name or Path(run_name).name != run_name or run_name in {".", ".."}:
        raise SystemExit("--run-name must be a simple folder name (no path separators).")
    if run_name.lower().startswith("cache_"):
        raise SystemExit("--run-name must not start with 'cache_' (reserved for image caches).")
    run_dir = artifact_root / run_name
    if args.fresh and run_dir.exists():
        resolved_run = run_dir.resolve()
        if resolved_run == artifact_root or not resolved_run.is_relative_to(artifact_root):
            raise SystemExit(f"Refusing to remove unsafe run folder: {resolved_run}")
        session_markers = {
            "session_state.json",
            "last_model.keras",
            "best_model.keras",
            "model_metadata.json",
            "training_history.json",
            "evaluation_metrics.json",
            "test_predictions.npz",
        }
        entries = {entry.name for entry in resolved_run.iterdir()}
        if entries and not (entries & session_markers):
            raise SystemExit(
                f"Refusing --fresh: {resolved_run} does not look like a training run folder."
            )
        shutil.rmtree(resolved_run)
    run_dir.mkdir(parents=True, exist_ok=True)

    state_path = run_dir / "session_state.json"
    last_model_path = run_dir / "last_model.keras"
    best_model_path = run_dir / "best_model.keras"

    config: dict[str, Any] = {
        "architecture": ARCHITECTURE,
        "img_size": int(args.img_size),
        "batch_size": int(args.batch_size),
        "learning_rate": float(args.learning_rate),
        "min_lr": float(MIN_LR),
        "lr_factor": float(LR_FACTOR),
        "lr_patience": int(LR_PATIENCE),
        "early_stop_patience": int(args.early_stop_patience),
        "min_delta": float(MIN_DELTA),
        "seed": int(SEED),
        "threshold": float(THRESHOLD),
        "val_fraction": float(args.val_fraction),
        "test_fraction": float(args.test_fraction),
    }
    # NOTE: epochs is intentionally not part of the fingerprint so an existing
    # session can be extended by rerunning with a larger --epochs.
    fingerprint = _config_fingerprint(config)

    cache = load_cache(cache_dir)
    images = cache["images"]
    labels = cache["labels"]
    split_codes = np.asarray(cache["split_codes"], dtype=np.uint8)
    row_count = int(labels.shape[0])
    cache_signature = str(cache["meta"]["signature"])

    state: dict[str, Any] | None = None
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SystemExit(
                f"Session state at {state_path} is unreadable ({exc}). Use --fresh to restart."
            ) from exc
        if state.get("config_fingerprint") != fingerprint:
            raise SystemExit(
                "This run folder already has a session with different training settings.\n"
                f"  Run folder: {run_dir}\n"
                "Use --fresh to restart it, or pass a different --run-name."
            )
        if state.get("cache_signature") != cache_signature:
            raise SystemExit(
                "The image cache changed since this session started (dataset/split modified).\n"
                f"  Run folder: {run_dir}\n"
                "Use --fresh to restart training with the new cache."
            )
        if state.get("status") == "completed" and int(state.get("epochs_done", 0)) >= args.epochs:
            print(f"Run '{run_name}' is already completed ({state.get('epochs_done')} epochs).")
            print(f"  Best epoch: {state.get('best_epoch')} | best val AUC: {state.get('best_val_auc')}")
            print(f"  Outputs: {run_dir}")
            print("Use --fresh to retrain from scratch, or a larger --epochs to continue training.")
            return 0

    invalid_mask = np.zeros(row_count, dtype=bool)
    if cache["invalid_indices"]:
        invalid_mask[np.asarray(cache["invalid_indices"], dtype=np.int64)] = True
    valid_mask = ~invalid_mask
    train_idx = np.flatnonzero(valid_mask & (split_codes == 0))
    val_idx = np.flatnonzero(valid_mask & (split_codes == 1))
    test_idx = np.flatnonzero(valid_mask & (split_codes == 2))
    if train_idx.size == 0 or val_idx.size == 0 or test_idx.size == 0:
        raise SystemExit(
            "Empty split after excluding unreadable images: "
            f"train={train_idx.size}, val={val_idx.size}, test={test_idx.size}"
        )

    started_at = _utc_now()
    history: list[dict[str, Any]] = []
    if state is None:
        start_epoch = 0
        best_val_auc = float("-inf")
        best_epoch: int | None = None
        current_lr = float(args.learning_rate)
        lr_wait = 0
        early_wait = 0
    else:
        started_at = str(state.get("started_at") or started_at)
        start_epoch = int(state.get("epochs_done", 0))
        history = list(state.get("history", []))
        saved_best = state.get("best_val_auc")
        best_val_auc = float("-inf") if saved_best is None else float(saved_best)
        best_epoch = state.get("best_epoch")
        current_lr = float(state.get("current_lr", args.learning_rate))
        lr_wait = int(state.get("lr_wait", 0))
        early_wait = int(state.get("early_stop_wait", 0))

    print("=" * 72)
    print(f"Wildfire CNN training | run folder: {run_dir}")
    print(f"Cache: {cache_dir} | signature: {cache_signature[:12]}...")
    print(f"Rows: total={row_count} valid={int(valid_mask.sum())} unreadable={int(invalid_mask.sum())}")
    print(f"      train={train_idx.size} val={val_idx.size} test={test_idx.size}")
    print(
        f"Config: img_size={args.img_size} batch={args.batch_size} epochs={args.epochs} "
        f"lr={args.learning_rate} early_stop={args.early_stop_patience}"
    )
    if start_epoch > 0:
        best_text = "n/a" if best_epoch is None else f"{best_val_auc:.4f} (epoch {best_epoch})"
        print(f"Resuming after epoch {start_epoch}; lr={current_lr:.6g}; best val AUC={best_text}")
    else:
        print("Starting a new training session.")
    print("=" * 72)

    tf = _require_tf()
    random.seed(SEED)
    np.random.seed(SEED)
    tf.keras.utils.set_random_seed(SEED)
    _configure_gpu(tf)
    gpu_names = [gpu.name for gpu in tf.config.list_physical_devices("GPU")]
    print(f"TensorFlow {tf.__version__} | GPUs: {gpu_names or 'none (CPU)'}")

    if state is not None and start_epoch > 0:
        if not last_model_path.exists():
            raise SystemExit(
                f"Session state says {start_epoch} epochs are done, but {last_model_path.name} is missing.\n"
                "Use --fresh to restart training from scratch."
            )
        try:
            model = tf.keras.models.load_model(str(last_model_path))
        except Exception as exc:
            raise SystemExit(
                f"Could not load {last_model_path.name} to resume ({exc}).\n"
                "Use --fresh to restart training from scratch."
            ) from exc
        _set_learning_rate(model, current_lr)
        print(f"Loaded {last_model_path.name} to resume.")
    else:
        model = build_model(tf, args.img_size, current_lr)
        model.summary(print_fn=print)


    stopped_early = False
    try:
        for epoch in range(start_epoch, args.epochs):
            epoch_started = time.time()
            train_ds = _make_dataset(
                tf,
                images,
                labels,
                train_idx,
                args.batch_size,
                args.img_size,
                shuffle=True,
                seed=SEED + epoch + 1,
                drop_remainder=True,
            )
            val_ds = _make_dataset(
                tf,
                images,
                labels,
                val_idx,
                args.batch_size,
                args.img_size,
                shuffle=False,
                seed=SEED,
                drop_remainder=False,
            )
            print(f"\n--- Epoch {epoch + 1}/{args.epochs} (lr={current_lr:.6g}) ---")
            fit_history = model.fit(
                train_ds,
                validation_data=val_ds,
                epochs=epoch + 1,
                initial_epoch=epoch,
                verbose=2,
            )
            epoch_metrics: dict[str, Any] = {
                "epoch": epoch + 1,
                "seconds": round(time.time() - epoch_started, 2),
                "learning_rate": float(current_lr),
            }
            for key, values in fit_history.history.items():
                epoch_metrics[key] = float(np.asarray(values[-1]))
            history.append(epoch_metrics)
            last_completed_epoch = epoch + 1

            val_auc = epoch_metrics.get("val_auc")
            valid_auc = val_auc is not None and bool(np.isfinite(val_auc))
            improved = valid_auc and float(val_auc) > best_val_auc + MIN_DELTA
            if improved:
                best_val_auc = float(val_auc)
                best_epoch = epoch + 1
                early_wait = 0
                lr_wait = 0
                _atomic_save_model(tf, model, best_model_path)
                print(
                    f"  New best val AUC: {best_val_auc:.4f} (epoch {best_epoch}) "
                    f"-> saved {best_model_path.name}"
                )
            else:
                early_wait += 1
                lr_wait += 1
                if best_epoch is not None:
                    print(
                        f"  No val AUC improvement (best {best_val_auc:.4f} @ epoch {best_epoch}); "
                        f"wait {early_wait}/{args.early_stop_patience}"
                    )

            if lr_wait >= LR_PATIENCE and current_lr > MIN_LR + 1e-12:
                current_lr = max(current_lr * LR_FACTOR, MIN_LR)
                _set_learning_rate(model, current_lr)
                lr_wait = 0
                print(f"  Val AUC plateau: learning rate reduced to {current_lr:.6g}")

            stop_now = early_wait >= args.early_stop_patience
            # Commit order: save the model first, then session_state.json.
            _atomic_save_model(tf, model, last_model_path)
            state = {
                "status": "in_progress",
                "run_name": run_name,
                "epochs_done": last_completed_epoch,
                "epochs_total": int(args.epochs),
                "config": {**config, "epochs": int(args.epochs)},
                "config_fingerprint": fingerprint,
                "cache_signature": cache_signature,
                "current_lr": float(current_lr),
                "best_val_auc": None if best_epoch is None else float(best_val_auc),
                "best_epoch": best_epoch,
                "lr_wait": int(lr_wait),
                "early_stop_wait": int(early_wait),
                "early_stopped": bool(stop_now),
                "history": history,
                "started_at": started_at,
                "updated_at": _utc_now(),
            }
            _atomic_write_json(state_path, state)
            _atomic_write_json(
                run_dir / "training_history.json",
                {
                    "config": state["config"],
                    "history": history,
                    "best_epoch": best_epoch,
                    "best_val_auc": state["best_val_auc"],
                    "early_stopped": bool(stop_now),
                    "updated_at": state["updated_at"],
                },
            )
            if stop_now:
                stopped_early = True
                print(
                    f"Early stopping after epoch {last_completed_epoch}: no val AUC improvement "
                    f"for {early_wait} epoch(s)."
                )
                break
    except KeyboardInterrupt:
        print(
            f"\nInterrupted after {len(history)} completed epoch(s). "
            "Progress is saved; rerun the same command to resume."
        )
        return 130

    if state is not None:
        stopped_early = bool(state.get("early_stopped", stopped_early))

    # ----- Final evaluation with the best validation-AUC checkpoint -----
    if not history:
        raise RuntimeError("No training history found; cannot evaluate.")
    if best_epoch is not None and best_model_path.exists():
        eval_model_path = best_model_path
    else:
        eval_model_path = last_model_path
    if not eval_model_path.exists():
        raise RuntimeError(f"No trained model found in {run_dir}.")
    print(f"\nEvaluating {eval_model_path.name} on held-out test split...")
    try:
        eval_model = tf.keras.models.load_model(str(eval_model_path))
    except Exception as exc:
        raise SystemExit(f"Could not load {eval_model_path.name} for evaluation ({exc}).") from exc

    evaluation = _evaluate_test(
        tf, eval_model, images, labels, test_idx, args.batch_size, args.img_size, run_dir
    )
    best_val_auc_value = None if best_epoch is None else float(best_val_auc)
    evaluation.update(
        {
            "model_file": eval_model_path.name,
            "best_epoch": best_epoch,
            "best_val_auc": best_val_auc_value,
            "evaluated_at": _utc_now(),
        }
    )
    _atomic_write_json(run_dir / "evaluation_metrics.json", evaluation)
    print("Test metrics:")
    for metric_name, metric_value in evaluation["metrics"].items():
        if metric_value is None:
            print(f"  {metric_name}: n/a")
        else:
            print(f"  {metric_name}: {metric_value:.4f}")
    print(f"  confusion matrix [[tn, fp], [fn, tp]]: {evaluation['confusion_matrix']}")

    completed_at = _utc_now()
    training_config = {**config, "epochs": int(args.epochs)}
    artifacts = {
        "best_model": best_model_path.name if (best_epoch is not None and best_model_path.exists()) else None,
        "last_model": last_model_path.name if last_model_path.exists() else None,
        "evaluated_model": eval_model_path.name,
        "evaluation_metrics": "evaluation_metrics.json",
        "training_history": "training_history.json",
        "test_predictions": "test_predictions.npz",
        "session_state": "session_state.json",
    }
    metadata = {
        "model_name": "wildfire_cnn_images",
        "model_version": "1.0.0",
        "architecture": ARCHITECTURE,
        "framework": "tensorflow",
        "framework_version": tf.__version__,
        "input": {
            "shape": [int(args.img_size), int(args.img_size), 3],
            "dtype": "float32",
            "value_range": [0.0, 255.0],
            "note": "RGB pixels in 0..255; the model rescales to 0..1 internally.",
        },
        "output": {
            "name": "post_fire_probability",
            "meaning": (
                "P(label=1): patch comes from the 'after' (post-fire / burn-scar) folder; "
                "label 0 = 'before' (pre-fire)."
            ),
            "threshold": float(THRESHOLD),
        },
        "labels": {"0": "before", "1": "after"},
        "dataset": {
            "images_root": str(images_root),
            "cache_dir": str(cache_dir),
            "cache_signature": cache_signature,
            "rows_total": int(row_count),
            "rows_valid": int(valid_mask.sum()),
            "rows_unreadable": int(invalid_mask.sum()),
            "train_rows": int(train_idx.size),
            "val_rows": int(val_idx.size),
            "test_rows": int(test_idx.size),
            "split": cache["meta"].get("split"),
            "preprocess": {
                "resize": [int(args.img_size), int(args.img_size)],
                "resample": "BILINEAR",
                "color": "RGB",
                "cache_dtype": "uint8",
            },
        },
        "training": {
            "config": training_config,
            "epochs_run": len(history),
            "best_epoch": best_epoch,
            "best_val_auc": best_val_auc_value,
            "early_stopped": stopped_early,
            "started_at": started_at,
            "completed_at": completed_at,
        },
        "test_metrics": evaluation["metrics"],
        "threshold": float(THRESHOLD),
        "artifacts": artifacts,
    }
    _atomic_write_json(run_dir / "model_metadata.json", metadata)

    completed_state = dict(state or {})
    completed_state.update(
        {
            "status": "completed",
            "epochs_done": len(history),
            "epochs_total": int(args.epochs),
            "config": training_config,
            "config_fingerprint": fingerprint,
            "cache_signature": cache_signature,
            "current_lr": float(current_lr),
            "best_val_auc": best_val_auc_value,
            "best_epoch": best_epoch,
            "lr_wait": int(lr_wait),
            "early_stop_wait": int(early_wait),
            "early_stopped": bool(stopped_early),
            "history": history,
            "started_at": started_at,
            "completed_at": completed_at,
            "updated_at": completed_at,
            "artifacts": artifacts,
        }
    )
    _atomic_write_json(state_path, completed_state)
    print(f"\nDone. Outputs saved in: {run_dir}")
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Train the DisasterGuard wildfire CNN on before/after satellite images (resumable).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--images-root", default=str(DEFAULT_IMAGES_ROOT))
    parser.add_argument("--artifact-dir", default=str(DEFAULT_ARTIFACT_DIR))
    parser.add_argument("--run-name", default=None, help="Session folder under artifact-dir (default: cnn_<img-size>)")
    parser.add_argument("--img-size", type=int, default=DEFAULT_IMG_SIZE, help="Input patch size (>=32, multiple of 16)")
    parser.add_argument("--epochs", type=int, default=DEFAULT_EPOCHS)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--learning-rate", type=float, default=DEFAULT_LEARNING_RATE)
    parser.add_argument(
        "--early-stop-patience",
        type=int,
        default=DEFAULT_EARLY_STOP_PATIENCE,
        help="Stop after this many epochs without val AUC improvement",
    )
    parser.add_argument("--val-fraction", type=float, default=DEFAULT_VAL_FRACTION)
    parser.add_argument("--test-fraction", type=float, default=DEFAULT_TEST_FRACTION)
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="Threads for building the image cache")
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE, help="Images per cache checkpoint")
    parser.add_argument("--fresh", action="store_true", help="Delete this run's session/models and train from scratch")
    parser.add_argument("--rebuild-cache", action="store_true", help="Force rebuilding the resized image cache")
    parser.add_argument("--build-cache-only", action="store_true", help="Only prepare/validate the image cache, then exit")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        return run_training(args)
    except KeyboardInterrupt:
        print("\nInterrupted. Progress up to the last completed epoch is saved; rerun to resume.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())




