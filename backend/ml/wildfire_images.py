"""Wildfire satellite-image dataset utilities for the DisasterGuard CNN.

Dataset layout (already present in the repo)::

    datasets/wildfire/images/
        before/fire_000000_20200101_before.png   -> label 0 (pre-fire)
        after/fire_000000_20200101_after.png     -> label 1 (post-fire / burn scar)

Task: binary image classification of before vs after satellite patches.
``metadata.csv`` has no fire/no-fire label because every sample is a FIRMS
fire detection, so labels come from the ``before`` / ``after`` folder names.

Splits
------
Splits are chronological date blocks: the latest date(s) (~10% of rows) are
held out for test, the previous date(s) (~10%) for validation, and everything
earlier is used for training. Every image from the same date stays in one
split, so near-duplicate tiles of the same fire day cannot leak across
train/validation/test.

Resumable cache
---------------
Decoding ~100k PNGs on every run would be slow, so images are resized once and
stored as a uint8 memory-mapped array (``images_uint8.npy``). Building the
cache is resumable: after every chunk a JSON checkpoint is written and a rerun
continues from the last processed image (Ctrl+C / crash / shutdown safe).

Only the standard library is required to scan/split; ``numpy`` and ``Pillow``
are imported lazily when the cache is built or loaded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

LABELS: dict[str, int] = {"before": 0, "after": 1}
LABEL_NAMES: dict[int, str] = {0: "before", 1: "after"}
SPLIT_CODES: dict[str, int] = {"train": 0, "val": 1, "test": 2}
FILENAME_RE = re.compile(r"^fire_(\d+)_(\d{8})_(before|after)\.png$")

DEFAULT_IMG_SIZE = 96
DEFAULT_VAL_FRACTION = 0.10
DEFAULT_TEST_FRACTION = 0.10
DEFAULT_WORKERS = min(8, os.cpu_count() or 1)
DEFAULT_CHUNK_SIZE = 2000

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_IMAGES_ROOT = REPO_ROOT / "datasets" / "wildfire" / "images"
DEFAULT_ARTIFACT_DIR = Path(__file__).resolve().parent / "artifacts" / "wildfire_cnn"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def parse_image_filename(filename: str) -> tuple[str, str, int, str] | None:
    """Parse ``fire_000000_20200101_before.png`` -> (sample_id, date, label, name)."""
    match = FILENAME_RE.match(filename)
    if match is None:
        return None
    sample_id, date, label_name = match.groups()
    return sample_id, date, LABELS[label_name], label_name


def scan_images(images_root: str | Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Scan ``before/`` and ``after/`` folders and return labelled rows + skipped names."""
    root = Path(images_root)
    if not root.is_dir():
        raise FileNotFoundError(f"Wildfire images root not found: {root}")

    rows: list[dict[str, Any]] = []
    skipped: list[str] = []
    for label_name in ("before", "after"):
        folder = root / label_name
        if not folder.is_dir():
            raise FileNotFoundError(f"Expected image folder not found: {folder}")
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.is_file():
                    continue
                parsed = parse_image_filename(entry.name)
                if parsed is None:
                    skipped.append(f"{label_name}/{entry.name}")
                    continue
                sample_id, date, label, _ = parsed
                rows.append(
                    {
                        "sample_id": sample_id,
                        "date": date,
                        "label": label,
                        "label_name": label_name,
                        "image": f"{label_name}/{entry.name}",
                        "bytes": int(entry.stat().st_size),
                    }
                )

    rows.sort(key=lambda row: (row["date"], row["sample_id"], row["label"]))
    skipped.sort()
    return rows, skipped


def summarize_rows(rows: list[dict[str, Any]], split: str | None = None) -> dict[str, Any]:
    """Counts and date range for all rows or one split."""
    subset = rows if split is None else [row for row in rows if row.get("split") == split]
    count = len(subset)
    positives = sum(1 for row in subset if row["label"] == 1)
    date_counts = Counter(row["date"] for row in subset)
    return {
        "rows": count,
        "before": count - positives,
        "after": positives,
        "positives": positives,
        "positive_rate": round(positives / count, 4) if count else 0.0,
        "unique_dates": len(date_counts),
        "date_min": min(date_counts) if date_counts else None,
        "date_max": max(date_counts) if date_counts else None,
        "dates": sorted(date_counts),
    }


def split_rows(
    rows: list[dict[str, Any]],
    val_fraction: float = DEFAULT_VAL_FRACTION,
    test_fraction: float = DEFAULT_TEST_FRACTION,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Assign chronological date-block splits in place and return (rows, split_info).

    The split boundaries are the date-block boundaries whose row counts are
    closest to the requested validation/test fractions. At least one date is
    kept for each split, so 4+ distinct dates are required.
    """
    if not rows:
        raise ValueError("No wildfire images found to split.")
    if not (0.0 < val_fraction < 1.0) or not (0.0 < test_fraction < 1.0):
        raise ValueError("val_fraction and test_fraction must be between 0 and 1.")
    if val_fraction + test_fraction >= 1.0:
        raise ValueError("val_fraction + test_fraction must be less than 1.")

    date_counts = Counter(row["date"] for row in rows)
    dates = sorted(date_counts)
    n_dates = len(dates)
    if n_dates < 4:
        raise ValueError(
            f"Need at least 4 distinct image dates for chronological date-block splits; found {n_dates}."
        )
    counts = [int(date_counts[date]) for date in dates]
    total = sum(counts)

    suffix = [0] * (n_dates + 1)
    for index in range(n_dates - 1, -1, -1):
        suffix[index] = suffix[index + 1] + counts[index]

    test_target = total * test_fraction
    # b = first date index of the test block; keep >= 2 dates for train+val.
    test_start = min(range(2, n_dates), key=lambda b: (abs(suffix[b] - test_target), b))
    val_target = total * val_fraction
    # a = first date index of the val block; keep >= 1 date for train and val.
    val_start = min(
        range(1, test_start),
        key=lambda a: (abs((suffix[a] - suffix[test_start]) - val_target), a),
    )

    date_to_split: dict[str, str] = {}
    for index, date in enumerate(dates):
        if index < val_start:
            date_to_split[date] = "train"
        elif index < test_start:
            date_to_split[date] = "val"
        else:
            date_to_split[date] = "test"
    for row in rows:
        row["split"] = date_to_split[row["date"]]

    split_info: dict[str, Any] = {
        "strategy": "chronological_date_blocks",
        "val_fraction": float(val_fraction),
        "test_fraction": float(test_fraction),
        "val_start_date": dates[val_start],
        "test_start_date": dates[test_start],
        "train": summarize_rows(rows, "train"),
        "val": summarize_rows(rows, "val"),
        "test": summarize_rows(rows, "test"),
    }
    return rows, split_info


def dataset_signature(rows: list[dict[str, Any]], img_size: int) -> str:
    """Sha256 over image paths, labels, splits, sizes and target size.

    Any change to the dataset, split or cache size changes the signature and
    forces the cache (and in-progress training session) to be invalidated.
    """
    digest = hashlib.sha256()
    digest.update(f"wildfire_images_v1|img_size={int(img_size)}\n".encode("ascii"))
    for row in rows:
        line = f"{row['image']}|{row['label']}|{row['split']}|{row['bytes']}\n"
        digest.update(line.encode("utf-8"))
    return digest.hexdigest()


def cache_dir_for(artifact_dir: str | Path, img_size: int) -> Path:
    return Path(artifact_dir) / f"cache_{int(img_size)}"


def _load_image(path: Path, img_size: int):
    """Open -> RGB -> resize -> uint8 array of shape (img_size, img_size, 3)."""
    import numpy as np
    from PIL import Image

    resample = getattr(Image, "Resampling", Image).BILINEAR
    with Image.open(path) as image:
        resized = image.convert("RGB").resize((img_size, img_size), resample)
        array = np.asarray(resized, dtype=np.uint8)
    if array.shape != (img_size, img_size, 3):
        raise ValueError(f"Unexpected image shape {array.shape} for {path.name}")
    return np.ascontiguousarray(array)


def _load_task(task: tuple[str, int]):
    """Thread worker: return (array, None) or (None, error message)."""
    path, img_size = task
    try:
        return _load_image(Path(path), img_size), None
    except Exception as exc:  # corrupt/truncated images must not abort the build
        return None, f"{Path(path).name}: {type(exc).__name__}: {exc}"


def _save_npy_atomic(path: Path, array) -> None:
    import numpy as np

    tmp = path.with_name(path.stem + ".tmp" + path.suffix)
    np.save(tmp, array)
    os.replace(tmp, path)


def _validate_existing_cache(
    cache_dir: Path, signature: str, img_size: int, row_count: int
) -> dict[str, Any] | None:
    """Return cache meta if a complete, matching cache exists, else None."""
    meta_path = cache_dir / "cache_meta.json"
    if not meta_path.exists():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if (
            not meta.get("complete")
            or meta.get("signature") != signature
            or int(meta.get("img_size", -1)) != int(img_size)
            or int(meta.get("row_count", -1)) != int(row_count)
        ):
            return None
        import numpy as np

        images = np.load(cache_dir / "images_uint8.npy", mmap_mode="r")
        labels = np.load(cache_dir / "labels.npy", mmap_mode="r")
        codes = np.load(cache_dir / "split_codes.npy", mmap_mode="r")
        try:
            ok = (
                images.shape == (row_count, img_size, img_size, 3)
                and images.dtype == np.uint8
                and labels.shape == (row_count,)
                and codes.shape == (row_count,)
                and (cache_dir / "manifest.json").exists()
            )
        finally:
            del images, labels, codes
        return meta if ok else None
    except Exception:
        return None


def build_cache(
    images_root: str | Path = DEFAULT_IMAGES_ROOT,
    cache_dir: str | Path | None = None,
    img_size: int = DEFAULT_IMG_SIZE,
    workers: int = DEFAULT_WORKERS,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    force: bool = False,
    val_fraction: float = DEFAULT_VAL_FRACTION,
    test_fraction: float = DEFAULT_TEST_FRACTION,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Build (or resume) the resized uint8 image cache. Safe to rerun after Ctrl+C."""
    img_size = int(img_size)
    if img_size < 16:
        raise ValueError("img_size must be at least 16.")
    workers = max(1, int(workers))
    chunk_size = max(1, int(chunk_size))
    cache_path = Path(cache_dir) if cache_dir is not None else cache_dir_for(DEFAULT_ARTIFACT_DIR, img_size)

    rows, skipped = scan_images(images_root)
    rows, split_info = split_rows(rows, val_fraction=val_fraction, test_fraction=test_fraction)
    signature = dataset_signature(rows, img_size)
    row_count = len(rows)
    root = Path(images_root)

    cache_path.mkdir(parents=True, exist_ok=True)
    images_path = cache_path / "images_uint8.npy"
    labels_path = cache_path / "labels.npy"
    codes_path = cache_path / "split_codes.npy"
    manifest_path = cache_path / "manifest.json"
    meta_path = cache_path / "cache_meta.json"
    ckpt_path = cache_path / "cache_checkpoint.json"

    if not force:
        existing_meta = _validate_existing_cache(cache_path, signature, img_size, row_count)
        if existing_meta is not None:
            log(f"[cache {img_size}px] reusing complete cache: {row_count} images in {cache_path}")
            return {
                **existing_meta,
                "cache_dir": str(cache_path),
                "cached": True,
                "signature": signature,
            }

    # Any stale complete-meta must go before we start writing (interrupted rebuilds
    # are driven by cache_checkpoint.json instead).
    if meta_path.exists():
        try:
            meta_path.unlink()
        except OSError:
            pass

    import numpy as np

    expected_shape = (row_count, img_size, img_size, 3)
    images = None
    start_index = 0
    invalid_indices: list[int] = []
    invalid_examples: list[str] = []
    resuming = False

    if not force and ckpt_path.exists() and images_path.exists():
        try:
            checkpoint = json.loads(ckpt_path.read_text(encoding="utf-8"))
            candidate = np.load(images_path, mmap_mode="r+")
            try:
                valid = (
                    checkpoint.get("signature") == signature
                    and int(checkpoint.get("img_size", -1)) == img_size
                    and candidate.shape == expected_shape
                    and candidate.dtype == np.uint8
                    and 0 <= int(checkpoint.get("next_index", -1)) <= row_count
                )
            except Exception:
                valid = False
            if valid:
                images = candidate
                start_index = int(checkpoint["next_index"])
                invalid_indices = [int(i) for i in checkpoint.get("invalid_indices", [])]
                invalid_examples = [str(e) for e in checkpoint.get("invalid_examples", [])]
                resuming = start_index > 0
                log(
                    f"[cache {img_size}px] resuming from image {start_index + 1}/{row_count} "
                    f"({start_index / row_count * 100:.1f}%)"
                )
            else:
                del candidate
        except Exception:
            images = None

    if images is None:
        start_index = 0
        invalid_indices = []
        invalid_examples = []
        resuming = False
        # A fresh build truncates/recreates the image memmap. On Windows an old
        # memmap that is still open (e.g. a load_cache() array held by the caller)
        # cannot be truncated, so surface a clear error instead of a cryptic OSError.
        if images_path.exists():
            try:
                images_path.unlink()
            except PermissionError as exc:
                raise RuntimeError(
                    f"Cannot rebuild cache at {cache_path}: {images_path.name} is still in use. "
                    "Release any arrays returned by load_cache() and try again."
                ) from exc
        # Drop any stale checkpoint before creating the memmap: if a --force
        # rebuild is interrupted during its first chunk, a rerun must start at 0.
        if ckpt_path.exists():
            try:
                ckpt_path.unlink()
            except OSError:
                pass
        images = np.lib.format.open_memmap(
            images_path, mode="w+", dtype=np.uint8, shape=expected_shape
        )
        _atomic_write_json(
            ckpt_path,
            {
                "signature": signature,
                "img_size": img_size,
                "row_count": row_count,
                "next_index": 0,
                "invalid_indices": [],
                "invalid_examples": [],
                "updated_at": _utc_now(),
            },
        )
        log(f"[cache {img_size}px] building cache for {row_count} images -> {cache_path}")

    started = time.time()
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for chunk_start in range(start_index, row_count, chunk_size):
                chunk = rows[chunk_start : chunk_start + chunk_size]
                tasks = [(str(root / row["image"]), img_size) for row in chunk]
                results = list(pool.map(_load_task, tasks))
                for offset, (array, error) in enumerate(results):
                    index = chunk_start + offset
                    if array is None:
                        images[index] = 0
                        invalid_indices.append(index)
                        if error and len(invalid_examples) < 20:
                            invalid_examples.append(error)
                    else:
                        images[index] = array
                images.flush()
                next_index = min(chunk_start + len(chunk), row_count)
                _atomic_write_json(
                    ckpt_path,
                    {
                        "signature": signature,
                        "img_size": img_size,
                        "row_count": row_count,
                        "next_index": next_index,
                        "invalid_indices": invalid_indices,
                        "invalid_examples": invalid_examples,
                        "updated_at": _utc_now(),
                    },
                )
                elapsed = time.time() - started
                processed = next_index - start_index
                rate = processed / elapsed if elapsed > 0 else 0.0
                remaining = row_count - next_index
                eta = remaining / rate if rate > 0 else 0.0
                log(
                    f"[cache {img_size}px] {next_index}/{row_count} "
                    f"({next_index / row_count * 100:.1f}%) | {rate:.1f} img/s | ETA {eta:.0f}s"
                )
    finally:
        # Release the memmap handle so Windows does not keep the file locked.
        del images

    labels = np.asarray([row["label"] for row in rows], dtype=np.uint8)
    split_codes = np.asarray([SPLIT_CODES[row["split"]] for row in rows], dtype=np.uint8)
    _save_npy_atomic(labels_path, labels)
    _save_npy_atomic(codes_path, split_codes)
    _atomic_write_json(
        manifest_path,
        {
            "signature": signature,
            "img_size": img_size,
            "row_count": row_count,
            "skipped_count": len(skipped),
            "skipped_files": skipped[:50],
            "split": split_info,
            "rows": rows,
        },
    )
    completed_at = _utc_now()
    meta = {
        "signature": signature,
        "img_size": img_size,
        "row_count": row_count,
        "complete": True,
        "invalid_indices": invalid_indices,
        "invalid_count": len(invalid_indices),
        "invalid_examples": invalid_examples,
        "skipped_count": len(skipped),
        "skipped_files": skipped[:50],
        "split": split_info,
        "cached": False,
        "created_at": completed_at,
        "updated_at": completed_at,
        "files": {
            "images": images_path.name,
            "labels": labels_path.name,
            "split_codes": codes_path.name,
            "manifest": manifest_path.name,
        },
    }
    _atomic_write_json(meta_path, meta)
    if ckpt_path.exists():
        try:
            ckpt_path.unlink()
        except OSError:
            pass
    log(
        f"[cache {img_size}px] ready: {row_count} images "
        f"({len(invalid_indices)} unreadable) -> {cache_path}"
    )
    return {**meta, "cache_dir": str(cache_path), "resumed": resuming}


def load_cache(cache_dir: str | Path) -> dict[str, Any]:
    """Open a completed cache; call ``build_cache`` first."""
    import numpy as np

    cache_path = Path(cache_dir)
    meta_path = cache_path / "cache_meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Cache metadata not found: {meta_path}. Run build_cache() first.")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if not meta.get("complete"):
        raise RuntimeError(f"Cache at {cache_path} is incomplete. Run build_cache() again to finish it.")
    row_count = int(meta["row_count"])
    img_size = int(meta["img_size"])
    images = np.load(cache_path / "images_uint8.npy", mmap_mode="r")
    labels = np.load(cache_path / "labels.npy", mmap_mode="r")
    split_codes = np.load(cache_path / "split_codes.npy", mmap_mode="r")
    if images.shape != (row_count, img_size, img_size, 3) or images.dtype != np.uint8:
        raise RuntimeError(f"Image cache shape/dtype mismatch: {images.shape}/{images.dtype}")
    if labels.shape != (row_count,) or split_codes.shape != (row_count,):
        raise RuntimeError("Label/split array shape mismatch with cached images.")
    return {
        "images": images,
        "labels": labels,
        "split_codes": split_codes,
        "invalid_indices": [int(i) for i in meta.get("invalid_indices", [])],
        "meta": meta,
        "cache_dir": cache_path,
    }


def _print_split_summary(split_info: dict[str, Any]) -> None:
    for split in ("train", "val", "test"):
        info = split_info[split]
        print(
            f"  {split:5s}: {info['rows']:6d} rows "
            f"({info['before']} before / {info['after']} after) | "
            f"dates {info['date_min']}..{info['date_max']} ({info['unique_dates']} days)"
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan/cache DisasterGuard wildfire satellite images.")
    parser.add_argument("--images-root", default=str(DEFAULT_IMAGES_ROOT))
    parser.add_argument("--artifact-dir", default=str(DEFAULT_ARTIFACT_DIR))
    parser.add_argument("--cache-dir", default=None, help="Default: <artifact-dir>/cache_<img-size>")
    parser.add_argument("--img-size", type=int, default=DEFAULT_IMG_SIZE)
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE)
    parser.add_argument("--build-cache", action="store_true", help="Resize images and write the resumable uint8 cache")
    parser.add_argument("--force", action="store_true", help="Rebuild the cache even if a complete one exists")
    args = parser.parse_args(argv)

    rows, skipped = scan_images(args.images_root)
    rows, split_info = split_rows(rows)
    print(f"Found {len(rows)} labelled images; skipped {len(skipped)} unrecognised file(s).")
    _print_split_summary(split_info)
    if skipped:
        print(f"  first skipped: {skipped[:5]}")
    if args.build_cache:
        cache_dir = Path(args.cache_dir) if args.cache_dir else cache_dir_for(args.artifact_dir, args.img_size)
        build_cache(
            images_root=args.images_root,
            cache_dir=cache_dir,
            img_size=args.img_size,
            workers=args.workers,
            chunk_size=args.chunk_size,
            force=args.force,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())



