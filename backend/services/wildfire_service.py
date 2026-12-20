"""Wildfire CNN inference service.

Loads the trained ``wildfire_cnn_v1`` artifacts and classifies 96x96 RGB
satellite patches as **pre-fire** (label 0) or **post-fire / burn scar**
(label 1). The served probability is therefore a burn-scar probability, not a
future wildfire-risk forecast.
"""

from __future__ import annotations

import io
import json
import logging
import os
import threading
from pathlib import Path
from typing import Optional

import numpy as np

logger = logging.getLogger("disasterguard.wildfire")

DEFAULT_ARTIFACT_ROOT = (
    Path(__file__).resolve().parents[1] / "ml" / "artifacts" / "wildfire_cnn"
)
DEFAULT_RUN_DIR = DEFAULT_ARTIFACT_ROOT / "cnn_96"

MODEL_FILENAME = os.getenv("WILDFIRE_MODEL_FILE", "best_model.keras")
FALLBACK_MODEL_FILENAME = "last_model.keras"
REQUIRED_METADATA = ("model_metadata.json", "evaluation_metrics.json")

MAX_UPLOAD_BYTES = int(os.getenv("WILDFIRE_MAX_UPLOAD_MB", "10")) * 1024 * 1024
MIN_IMAGE_SIDE = 16
MAX_IMAGE_PIXELS = 40_000_000

_bundle_lock = threading.Lock()
_predict_lock = threading.Lock()
_bundle: Optional[dict] = None


def _resolve_artifact_dir() -> Path:
    """Resolve the run folder that contains the trained model.

    Priority: ``WILDFIRE_MODEL_DIR`` env var, then ``cnn_96``, then the newest
    ``cnn_*`` run that has metadata. Keeping the fallback makes the service work
    if training used a custom ``--run-name``.
    """
    configured = os.getenv("WILDFIRE_MODEL_DIR")
    if configured and configured.strip():
        return Path(configured).expanduser().resolve()

    if (DEFAULT_RUN_DIR / "model_metadata.json").exists():
        return DEFAULT_RUN_DIR

    candidates = [
        path
        for path in DEFAULT_ARTIFACT_ROOT.glob("cnn_*")
        if path.is_dir() and (path / "model_metadata.json").exists()
    ]
    if candidates:
        return max(candidates, key=lambda path: path.stat().st_mtime)
    return DEFAULT_RUN_DIR


ARTIFACT_DIR = _resolve_artifact_dir()


def _model_path() -> Path:
    preferred = ARTIFACT_DIR / MODEL_FILENAME
    if preferred.exists():
        return preferred
    fallback = ARTIFACT_DIR / FALLBACK_MODEL_FILENAME
    if fallback.exists():
        return fallback
    raise FileNotFoundError(
        f"Wildfire CNN model not found in {ARTIFACT_DIR} "
        f"(looked for {MODEL_FILENAME} and {FALLBACK_MODEL_FILENAME})."
    )


def _validate_artifacts() -> None:
    missing = [name for name in REQUIRED_METADATA if not (ARTIFACT_DIR / name).exists()]
    if missing:
        raise FileNotFoundError(
            f"Wildfire CNN artifacts missing: {', '.join(missing)} in {ARTIFACT_DIR}"
        )
    _model_path()


def _load_bundle() -> dict:
    global _bundle
    if _bundle is None:
        with _bundle_lock:
            if _bundle is None:
                _validate_artifacts()
                import tensorflow as tf

                metadata = json.loads((ARTIFACT_DIR / "model_metadata.json").read_text(encoding="utf-8"))
                evaluation = json.loads(
                    (ARTIFACT_DIR / "evaluation_metrics.json").read_text(encoding="utf-8")
                )

                input_shape = list(metadata.get("input", {}).get("shape") or [])
                if len(input_shape) != 3 or input_shape[2] != 3:
                    raise ValueError(
                        f"Unsupported model input shape in model_metadata.json: {input_shape}"
                    )
                if metadata.get("framework") != "tensorflow":
                    raise ValueError(
                        f"Unsupported framework {metadata.get('framework')!r}; expected 'tensorflow'."
                    )

                model_path = _model_path()
                logger.info("Loading Wildfire CNN from %s", model_path)
                model = tf.keras.models.load_model(str(model_path), compile=False)
                model_shape = list(model.input_shape[1:])
                if model_shape != input_shape:
                    raise ValueError(
                        f"Model input shape {model_shape} does not match metadata {input_shape}."
                    )

                threshold = float(metadata.get("threshold", 0.5))
                if not 0.0 < threshold < 1.0:
                    raise ValueError(f"Invalid probability threshold: {threshold}")

                _bundle = {
                    "model": model,
                    "metadata": metadata,
                    "evaluation": evaluation,
                    "input_shape": tuple(int(value) for value in input_shape),
                    "threshold": threshold,
                    "model_path": model_path,
                }
                logger.info(
                    "Wildfire CNN loaded: version=%s input=%s threshold=%s",
                    metadata.get("model_version"),
                    input_shape,
                    threshold,
                )
    return _bundle


def preload_model() -> dict:
    """Load artifacts during application startup. Raises on failure."""
    return _load_bundle()


def _risk_level(probability: float) -> str:
    if probability >= 0.75:
        return "extreme"
    if probability >= 0.50:
        return "high"
    if probability >= 0.25:
        return "moderate"
    return "low"


def _read_image(data: bytes) -> tuple[np.ndarray, int, int]:
    """Decode uploaded bytes to an RGB uint8 array and original dimensions."""
    if not data:
        raise ValueError("Uploaded image is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(
            f"Image is too large ({len(data) / 1024 / 1024:.1f} MB); "
            f"maximum is {MAX_UPLOAD_BYTES / 1024 / 1024:.0f} MB."
        )

    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as raw:
            width, height = raw.size
            if width < MIN_IMAGE_SIDE or height < MIN_IMAGE_SIDE:
                raise ValueError(
                    f"Image is too small ({width}x{height}); minimum side is {MIN_IMAGE_SIDE}px."
                )
            if width * height > MAX_IMAGE_PIXELS:
                raise ValueError(
                    f"Image resolution is too large ({width}x{height}); "
                    f"maximum is {MAX_IMAGE_PIXELS} pixels."
                )
            raw.load()
            image = ImageOps.exif_transpose(raw).convert("RGB")
    except ValueError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise ValueError("Uploaded file is not a readable image (PNG/JPEG/WebP).") from exc

    bundle = _load_bundle()
    target_h, target_w = bundle["input_shape"][:2]
    resample = getattr(Image, "Resampling", Image).BILINEAR
    resized = image.resize((target_w, target_h), resample)
    array = np.asarray(resized, dtype=np.float32)
    if array.shape != (target_h, target_w, 3):
        raise ValueError(f"Unexpected preprocessed image shape: {array.shape}")
    return array, width, height


def _classify(probability: float, threshold: float) -> dict:
    probability = float(probability)
    if not np.isfinite(probability) or probability < 0.0 or probability > 1.0:
        raise ValueError("Model returned an invalid probability.")
    detected = probability >= threshold
    return {
        "post_fire_probability": round(probability, 4),
        "burn_scar_detected": bool(detected),
        "label": "post_fire" if detected else "pre_fire",
        "risk_score": int(round(probability * 100)),
        "risk_level": _risk_level(probability),
        "confidence": round(max(probability, 1.0 - probability), 4),
        "threshold_used": threshold,
    }


def _store_prediction(result: dict, filename: Optional[str]) -> None:
    try:
        from database.db_wildfire import save_wildfire_prediction
    except ImportError:  # pragma: no cover - package-style import
        try:
            from backend.database.db_wildfire import save_wildfire_prediction
        except ImportError:
            return
    try:
        save_wildfire_prediction(result, filename=filename)
    except Exception as exc:  # pragma: no cover - persistence must never break inference
        logger.warning("Wildfire prediction persistence failed: %s", exc)


_CONTEXT_TEXT_KEYS = ("source", "source_label", "attribution", "imagery_date")
_CONTEXT_NUMBER_KEYS = ("latitude", "longitude", "patch_km", "zoom")


def _sanitize_satellite_context(context: Optional[dict]) -> Optional[dict]:
    """Keep only small, JSON-safe fields describing where a satellite image came from."""
    if not isinstance(context, dict):
        return None
    cleaned: dict = {}
    for key in _CONTEXT_NUMBER_KEYS:
        value = context.get(key)
        if value is None or isinstance(value, bool):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if np.isfinite(number):
            cleaned[key] = number
    for key in _CONTEXT_TEXT_KEYS:
        value = context.get(key)
        if isinstance(value, str) and value.strip():
            cleaned[key] = value.strip()[:200]
    bbox = context.get("bbox")
    if isinstance(bbox, dict):
        safe_bbox = {}
        for key in ("north", "south", "west", "east"):
            try:
                number = float(bbox.get(key))
            except (TypeError, ValueError):
                continue
            if np.isfinite(number):
                safe_bbox[key] = round(number, 6)
        if safe_bbox:
            cleaned["bbox"] = safe_bbox
    return cleaned or None


def predict_image(
    data: bytes,
    filename: Optional[str] = None,
    content_type: Optional[str] = None,
    context: Optional[dict] = None,
) -> dict:
    """Classify one image patch as pre-fire or post-fire / burn scar."""
    bundle = _load_bundle()
    array, width, height = _read_image(data)
    batch = array[None, ...]

    with _predict_lock:
        outputs = bundle["model"](batch, training=False)
    probability = float(np.asarray(outputs).reshape(-1)[0])

    threshold = float(bundle["threshold"])
    prediction = _classify(probability, threshold)
    metadata = bundle["metadata"]
    satellite_context = _sanitize_satellite_context(context)

    result = {
        "success": True,
        "model": {
            "name": metadata.get("model_name"),
            "version": metadata.get("model_version"),
            "architecture": metadata.get("architecture"),
            "input_size": list(bundle["input_shape"][:2]),
            "threshold": threshold,
        },
        "prediction": prediction,
        "input": {
            "filename": (filename or "uploaded_image")[:255],
            "content_type": content_type,
            "width": width,
            "height": height,
            "resized_to": list(bundle["input_shape"][:2]),
        },
        "interpretation": (
            "High probability that this satellite patch is post-fire and contains "
            "a burn scar; low probability means it looks like the pre-fire patch."
        ),
        "disclaimer": (
            "This model compares before/after satellite patches. It detects "
            "post-fire burn scars and does not forecast future fire occurrence. "
            "The model was trained on 2020 before/after patches; accuracy can drop "
            "on imagery from other dates, sensors or regions."
        ),
    }
    if satellite_context:
        result["input"]["satellite"] = satellite_context
    _store_prediction(result, filename)
    return result


def recent_predictions(limit: int = 20) -> dict:
    try:
        from database.db_wildfire import list_wildfire_predictions
    except ImportError:  # pragma: no cover - package-style import
        from backend.database.db_wildfire import list_wildfire_predictions

    limit = max(1, min(int(limit), 100))
    records = list_wildfire_predictions(limit=limit)
    return {
        "success": True,
        "count": len(records),
        "records": records,
    }


def model_info() -> dict:
    bundle = _load_bundle()
    metadata = bundle["metadata"]
    evaluation = bundle["evaluation"]
    dataset = metadata.get("dataset", {})
    training = metadata.get("training", {})
    split = dataset.get("split", {})

    return {
        "success": True,
        "model": {
            "name": metadata.get("model_name"),
            "version": metadata.get("model_version"),
            "architecture": metadata.get("architecture"),
            "framework": metadata.get("framework"),
            "framework_version": metadata.get("framework_version"),
            "task": "binary_image_classification",
            "input": metadata.get("input"),
            "output": metadata.get("output"),
            "labels": metadata.get("labels"),
            "threshold": bundle["threshold"],
        },
        "metrics": metadata.get("test_metrics") or evaluation.get("metrics") or {},
        "evaluation": {
            "rows": evaluation.get("rows"),
            "confusion_matrix": evaluation.get("confusion_matrix"),
            "best_epoch": evaluation.get("best_epoch"),
            "evaluated_at": evaluation.get("evaluated_at"),
        },
        "training": {
            "epochs_run": training.get("epochs_run"),
            "best_epoch": training.get("best_epoch"),
            "best_val_auc": training.get("best_val_auc"),
            "early_stopped": training.get("early_stopped"),
            "started_at": training.get("started_at"),
            "completed_at": training.get("completed_at"),
        },
        "dataset": {
            "rows_total": dataset.get("rows_total"),
            "rows_valid": dataset.get("rows_valid"),
            "rows_unreadable": dataset.get("rows_unreadable"),
            "train_rows": dataset.get("train_rows"),
            "val_rows": dataset.get("val_rows"),
            "test_rows": dataset.get("test_rows"),
            "split_strategy": split.get("strategy"),
            "val_start_date": split.get("val_start_date"),
            "test_start_date": split.get("test_start_date"),
        },
        "artifact_status": {
            "model": True,
            "model_file": bundle["model_path"].name,
            "metadata": (ARTIFACT_DIR / "model_metadata.json").exists(),
            "evaluation_metrics": (ARTIFACT_DIR / "evaluation_metrics.json").exists(),
        },
        "disclaimer": (
            "The classifier distinguishes pre-fire and post-fire (burn-scar) "
            "patches. It is not a live fire-spread or future-risk forecasting model."
        ),
    }
