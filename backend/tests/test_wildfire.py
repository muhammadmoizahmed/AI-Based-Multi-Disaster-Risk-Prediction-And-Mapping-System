import asyncio
import io
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from main import app
from services import wildfire_service as svc

ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "ml" / "artifacts" / "wildfire_cnn" / "cnn_96"


def _make_image_bytes(color=(30, 120, 40), size=(128, 96), fmt="PNG", mode="RGB") -> bytes:
    rng = np.random.default_rng(0)
    base = np.zeros((size[1], size[0], 3), dtype=np.int16)
    base[:, :] = color
    base = np.clip(base + rng.integers(-10, 10, size=base.shape), 0, 255).astype(np.uint8)
    if mode == "L":
        image = Image.fromarray(base[:, :, 0], mode="L")
    elif mode == "RGBA":
        alpha = np.full(base.shape[:2] + (1,), 255, dtype=np.uint8)
        image = Image.fromarray(np.concatenate([base, alpha], axis=2), mode="RGBA")
    else:
        image = Image.fromarray(base, mode=mode)
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return buffer.getvalue()


async def _request(method, path, **kwargs):
    from httpx import ASGITransport, AsyncClient

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(method, path, **kwargs)


@pytest.fixture(scope="session")
def bundle():
    return svc._load_bundle()


def test_artifacts_exist():
    for name in [
        "best_model.keras",
        "model_metadata.json",
        "evaluation_metrics.json",
        "test_predictions.npz",
    ]:
        assert (ARTIFACT_DIR / name).exists(), name
    assert svc.ARTIFACT_DIR == ARTIFACT_DIR


def test_bundle_metadata(bundle):
    meta = bundle["metadata"]
    assert meta["model_name"] == "wildfire_cnn_images"
    assert meta["architecture"] == "wildfire_cnn_v1"
    assert meta["framework"] == "tensorflow"
    assert tuple(bundle["input_shape"]) == (96, 96, 3)
    assert bundle["threshold"] == 0.5
    assert list(bundle["model"].input_shape)[1:] == [96, 96, 3]


def test_risk_levels():
    assert svc._risk_level(0.0) == "low"
    assert svc._risk_level(0.24) == "low"
    assert svc._risk_level(0.25) == "moderate"
    assert svc._risk_level(0.49) == "moderate"
    assert svc._risk_level(0.5) == "high"
    assert svc._risk_level(0.74) == "high"
    assert svc._risk_level(0.75) == "extreme"


def test_classify_probability():
    high = svc._classify(0.93, 0.5)
    assert high["burn_scar_detected"] is True
    assert high["label"] == "post_fire"
    assert high["risk_level"] == "extreme"
    assert high["risk_score"] == 93
    low = svc._classify(0.05, 0.5)
    assert low["burn_scar_detected"] is False
    assert low["label"] == "pre_fire"
    assert low["risk_level"] == "low"
    with pytest.raises(ValueError):
        svc._classify(float("nan"), 0.5)
    with pytest.raises(ValueError):
        svc._classify(1.5, 0.5)


def test_predict_image_valid(bundle):
    data = _make_image_bytes((30, 120, 40), (128, 96), "PNG")
    result = svc.predict_image(data, "test_green.png", "image/png")
    assert result["success"] is True
    prediction = result["prediction"]
    assert 0.0 <= prediction["post_fire_probability"] <= 1.0
    assert prediction["label"] in {"pre_fire", "post_fire"}
    assert prediction["burn_scar_detected"] == (prediction["post_fire_probability"] >= 0.5)
    assert prediction["risk_level"] in {"low", "moderate", "high", "extreme"}
    assert prediction["threshold_used"] == 0.5
    assert result["model"]["name"] == "wildfire_cnn_images"
    assert result["model"]["input_size"] == [96, 96]
    assert result["input"]["width"] == 128 and result["input"]["height"] == 96
    assert result["input"]["resized_to"] == [96, 96]
    assert "burn scar" in result["disclaimer"].lower()


def test_predict_image_grayscale_and_rgba():
    gray = svc.predict_image(_make_image_bytes(mode="L", fmt="PNG"))
    rgba = svc.predict_image(_make_image_bytes(mode="RGBA", fmt="PNG"))
    for result in (gray, rgba):
        assert 0.0 <= result["prediction"]["post_fire_probability"] <= 1.0
    assert gray["input"]["filename"] == "uploaded_image"
    assert rgba["input"]["filename"] == "uploaded_image"


def test_predict_image_rejects_corrupt_and_tiny():
    with pytest.raises(ValueError):
        svc.predict_image(b"not an image")
    with pytest.raises(ValueError):
        svc.predict_image(b"")
    tiny = _make_image_bytes(size=(8, 8), fmt="PNG")
    with pytest.raises(ValueError):
        svc.predict_image(tiny)


def test_model_info(bundle):
    info = svc.model_info()
    assert info["success"] is True
    assert info["model"]["name"] == "wildfire_cnn_images"
    assert info["model"]["version"] == "1.0.0"
    assert info["model"]["threshold"] == 0.5
    assert info["model"]["input"]["shape"] == [96, 96, 3]
    assert info["dataset"]["test_rows"] == 9504
    assert info["dataset"]["split_strategy"] == "chronological_date_blocks"
    assert info["metrics"]["roc_auc"] > 0.9
    assert info["metrics"]["accuracy"] > 0.9
    assert info["artifact_status"]["model"] is True
    # Internal absolute paths from training metadata are not exposed.
    assert "cache_dir" not in json.dumps(info["dataset"])


def test_api_model_info():
    response = asyncio.run(_request("GET", "/api/wildfire/model-info"))
    assert response.status_code == 200
    body = response.json()
    assert body["model"]["version"] == "1.0.0"
    assert body["model"]["input"]["shape"] == [96, 96, 3]


def test_api_predict_upload():
    files = {"file": ("patch.png", _make_image_bytes((210, 130, 40)), "image/png")}
    response = asyncio.run(_request("POST", "/api/wildfire/predict", files=files))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    prediction = body["prediction"]
    assert 0.0 <= prediction["post_fire_probability"] <= 1.0
    assert prediction["threshold_used"] == 0.5
    assert body["input"]["filename"] == "patch.png"


def test_api_predict_rejects_bad_uploads():
    files = {"file": ("patch.txt", b"hello", "text/plain")}
    response = asyncio.run(_request("POST", "/api/wildfire/predict", files=files))
    assert response.status_code == 415

    files = {"file": ("broken.png", b"not a png", "image/png")}
    response = asyncio.run(_request("POST", "/api/wildfire/predict", files=files))
    assert response.status_code == 422

    files = {"file": ("empty.png", b"", "image/png")}
    response = asyncio.run(_request("POST", "/api/wildfire/predict", files=files))
    assert response.status_code == 422


def test_api_predict_oversize(monkeypatch):
    monkeypatch.setattr("routes.wildfire.MAX_UPLOAD_BYTES", 32)
    files = {"file": ("big.png", _make_image_bytes(), "image/png")}
    response = asyncio.run(_request("POST", "/api/wildfire/predict", files=files))
    assert response.status_code == 413


def test_api_predictions():
    response = asyncio.run(_request("GET", "/api/wildfire/predictions?limit=5"))
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert isinstance(body["records"], list)


def test_api_ready_includes_wildfire():
    response = asyncio.run(_request("GET", "/ready"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["wildfire_cnn_model"] == "1.0.0"
    assert body["wildfire_cnn_input"] == [96, 96, 3]


def test_local_history_fallback(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from database import db_wildfire as dbw

    monkeypatch.setenv("WILDFIRE_STORE_PREDICTIONS", "true")
    monkeypatch.setenv("WILDFIRE_SQLITE_PATH", str(tmp_path / "wildfire_test.db"))

    @contextmanager
    def local_only():
        with dbw._local_connection() as conn:
            yield conn, True

    monkeypatch.setattr(dbw, "_connection", local_only)

    result = {
        "model": {"version": "1.0.0"},
        "prediction": {
            "post_fire_probability": 0.91,
            "burn_scar_detected": True,
            "label": "post_fire",
            "risk_level": "extreme",
            "confidence": 0.91,
            "threshold_used": 0.5,
        },
        "input": {
            "filename": "patch.png",
            "content_type": "image/png",
            "width": 256,
            "height": 256,
            "resized_to": [96, 96],
        },
    }
    assert dbw.save_wildfire_prediction(result, filename="patch.png") is True
    records = dbw.list_wildfire_predictions(limit=5)
    assert len(records) == 1
    record = records[0]
    assert record["filename"] == "patch.png"
    assert record["predicted"] is True
    assert record["probability"] == 0.91
    assert record["risk_level"] == "extreme"
    assert record["timestamp"]

    monkeypatch.setenv("WILDFIRE_STORE_PREDICTIONS", "false")
    assert dbw.save_wildfire_prediction(result, filename="ignored.png") is False
    assert len(dbw.list_wildfire_predictions(limit=5)) == 1
