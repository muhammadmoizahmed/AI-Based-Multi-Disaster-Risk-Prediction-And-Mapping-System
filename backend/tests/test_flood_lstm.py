import json
from pathlib import Path

import numpy as np
import pytest
import asyncio
from httpx import ASGITransport, AsyncClient

from services.flood_lstm_service import (
    _load_bundle,
    _load_history,
    _risk_level,
    list_cities,
    model_info,
    predict_by_city,
    predict_sequence,
)
from main import app

ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "ml" / "artifacts" / "flood_lstm"
SUPPORTED_CITIES = ["Karachi", "Lahore", "Peshawar"]


@pytest.fixture(scope="session")
def bundle():
    return _load_bundle()


def test_artifacts_exist():
    for name in [
        "flood_lstm.keras",
        "scaler.joblib",
        "feature_schema.json",
        "model_metadata.json",
        "evaluation_metrics.json",
        "training_history.json",
    ]:
        assert (ARTIFACT_DIR / name).exists(), name


def test_bundle_metadata(bundle):
    meta = bundle["metadata"]
    assert meta["model_name"] == "flood_lstm"
    assert meta["lookback"] == 14
    assert meta["framework"] == "tensorflow"
    assert len(bundle["features"]) == 7


def test_feature_schema(bundle):
    schema = json.loads((ARTIFACT_DIR / "feature_schema.json").read_text())
    assert schema == bundle["features"]
    assert schema == [
        "rainfall_mm",
        "river_level_m",
        "latitude",
        "longitude",
        "days_since_previous",
        "month_sin",
        "month_cos",
    ]


def test_model_input_shape(bundle):
    assert bundle["model"].input_shape == (None, 14, 7)


def test_scaler_transform(bundle):
    x = np.zeros((14, 7), dtype=float)
    y = bundle["scaler"].transform(x)
    assert y.shape == (14, 7)


def test_risk_levels():
    assert _risk_level(0.0) == "low"
    assert _risk_level(0.24) == "low"
    assert _risk_level(0.25) == "moderate"
    assert _risk_level(0.49) == "moderate"
    assert _risk_level(0.5) == "high"
    assert _risk_level(0.74) == "high"
    assert _risk_level(0.75) == "extreme"


def test_risk_levels_relative_to_threshold():
    from services.flood_lstm_service import _risk_level

    assert _risk_level(0.10) == "low"
    assert _risk_level(0.30) == "moderate"
    assert _risk_level(0.55) == "high"
    assert _risk_level(0.80) == "extreme"
    # A custom overall threshold shifts the bands proportionally.
    assert _risk_level(0.15, 0.4) == "low"
    assert _risk_level(0.25, 0.4) == "moderate"
    assert _risk_level(0.45, 0.4) == "high"
    assert _risk_level(0.65, 0.4) == "extreme"


def test_overall_threshold_from_history():
    from services.flood_lstm_service import overall_threshold

    info = overall_threshold()
    assert 0.0 < info["threshold"] < 1.0
    assert info["source"] == "historical_dataset"
    assert info["samples"] > 0
    assert info["f1"] is not None and 0.0 <= info["f1"] <= 1.0


def test_invalid_sequence_shape():
    with pytest.raises(ValueError):
        predict_sequence([[1.0] * 7] * 13)
    with pytest.raises(ValueError):
        predict_sequence([[1.0] * 6] * 14)
    with pytest.raises(ValueError):
        predict_sequence([[1.0] * 7] * 14 + [[np.nan] * 7])


def test_valid_sequence_prediction():
    seq = [[0.0, 1.0, 24.8, 67.0, 1.0, 0.5, 0.5] for _ in range(14)]
    result = predict_sequence(seq)
    assert result["success"] is True
    assert 0.0 <= result["prediction"]["flood_probability"] <= 1.0
    assert result["prediction"]["risk_level"] in {"low", "moderate", "high", "extreme"}


def test_city_prediction():
    for city in SUPPORTED_CITIES:
        result = predict_by_city(city)
        assert result["success"] is True
        assert result["city"] == city
        assert result["location"]["city"] == city
        assert len(result["observation"]) == 6
        assert 0.0 <= result["prediction"]["flood_probability"] <= 1.0


def test_insufficient_history():
    # Any city with fewer than 14 records should raise; use a tiny city if present.
    history = _load_history()
    counts = history.groupby("city").size()
    small = [city for city, count in counts.items() if count < 14]
    if small:
        with pytest.raises(ValueError):
            predict_by_city(small[0])


def test_model_info():
    info = model_info()
    assert info["success"] is True
    assert info["model"]["type"] == "LSTM"
    assert info["model"]["lookback"] == 14
    assert info["model"]["feature_count"] == 7
    assert info["metrics"]["accuracy"] > 0


def test_list_cities():
    data = list_cities()
    assert data["success"] is True
    assert len(data["cities"]) > 0
    assert all(item["required_records"] == 14 for item in data["cities"])


async def _request(method, path, **kwargs):
    from main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(method, path, **kwargs)


def test_api_model_info():
    response = asyncio.run(_request("GET", "/api/flood-lstm/model-info"))
    assert response.status_code == 200
    assert response.json()["model"]["version"] == "1.0.0"


def test_api_predict():
    payload = {"sequence": [[0.0, 1.0, 24.8, 67.0, 1.0, 0.5, 0.5] for _ in range(14)]}
    response = asyncio.run(_request("POST", "/api/flood-lstm/predict", json=payload))
    assert response.status_code == 200
    assert "prediction" in response.json()


def test_api_invalid_predict():
    payload = {"sequence": [[1.0]]}
    response = asyncio.run(_request("POST", "/api/flood-lstm/predict", json=payload))
    assert response.status_code in {400, 422}


def test_api_predict_by_city():
    response = asyncio.run(_request("GET", "/api/flood-lstm/predict-by-city", params={"city": "Karachi"}))
    assert response.status_code == 200
    assert response.json()["city"] == "Karachi"


def test_api_cities():
    response = asyncio.run(_request("GET", "/api/flood-lstm/cities"))
    assert response.status_code == 200
    assert response.json()["lookback"] == 14


def test_api_ready_includes_flood():
    response = asyncio.run(_request("GET", "/ready"))
    assert response.status_code == 200
    assert "flood_lstm_model" in response.json()

def test_live_prediction_uses_only_live_weather(monkeypatch):
    import services.flood_lstm_service as svc

    monkeypatch.setattr(
        svc,
        "_live_weather_for",
        lambda lat, lon: {
            "available": True,
            "rainfall_mm": 75.0,
            "rain_last_hour_mm": 75.0,
            "forecast_24h_mm": 10.0,
            "temperature_c": 30.0,
            "source": "test",
        },
    )
    captured = {}
    original = svc._predict_array

    def spy(sequence, **kwargs):
        captured["sequence"] = np.asarray(sequence, dtype=float).copy()
        return original(sequence, **kwargs)

    monkeypatch.setattr(svc, "_predict_array", spy)
    result = svc.predict_by_city_live("Hyderabad")
    assert result["data_source"] == "live_weather"
    assert result["input_mode"] == "live_only"
    assert result["observation"]["rainfall_mm"] == 75.0
    assert result["observation"]["river_estimated"] is True
    assert 0.0 <= result["prediction"]["flood_probability"] <= 1.0
    assert result["decision_threshold"]["source"] == "historical_dataset"
    assert result["prediction"]["threshold_used"] == result["decision_threshold"]["value"]
    seq = captured["sequence"]
    assert seq.shape == (svc.MIN_HISTORY, len(svc.FEATURE_COLUMNS))
    # Every timestep comes from the live API: no stale historical row is fed in.
    assert np.allclose(seq, seq[-1])
    assert np.allclose(seq[:, 0], 75.0)


def test_live_prediction_requires_weather(monkeypatch):
    import services.flood_lstm_service as svc

    monkeypatch.setattr(
        svc,
        "_live_weather_for",
        lambda lat, lon: {"available": False, "reason": "offline"},
    )
    with pytest.raises(ValueError, match="Live weather data is unavailable"):
        svc.predict_by_city_live("Karachi")


def test_auto_dispatch_selects_live(monkeypatch):
    import services.flood_lstm_service as svc

    monkeypatch.setattr(
        svc,
        "_live_weather_for",
        lambda lat, lon: {"available": True, "rainfall_mm": 10.0, "forecast_24h_mm": 0.0, "source": "test"},
    )
    assert svc.predict_by_city_auto("Karachi", live=True)["data_source"] == "live_weather"
    assert svc.predict_by_city_auto("Karachi", live=False)["data_source"] == "historical_dataset"


def test_live_prediction_supports_catalog_city(monkeypatch):
    import services.flood_lstm_service as svc

    # Islamabad has no flood dataset history but is in the app city catalog.
    monkeypatch.setattr(
        svc,
        "_live_weather_for",
        lambda lat, lon: {
            "available": True,
            "rainfall_mm": 5.0,
            "rain_last_hour_mm": 5.0,
            "forecast_24h_mm": 0.0,
            "source": "test",
        },
    )
    result = svc.predict_by_city_live("Islamabad")
    assert result["city"] == "Islamabad"
    assert result["data_source"] == "live_weather"
    assert result["input_mode"] == "live_only"
    assert result["location"]["latitude"] == 33.6844
    assert result["observation"]["date"] == result["last_observation_date"]
    assert 0.0 <= result["prediction"]["flood_probability"] <= 1.0


def test_live_weather_coordinates_use_real_city():
    from services.flood_lstm_service import _catalog_coordinates

    # Swat's dataset point is a mountain location; the live lookup should use
    # the city (Mingora) instead.
    lat, lon = _catalog_coordinates("Swat", 35.223, 72.426)
    assert abs(lat - 34.7795) < 0.01 and abs(lon - 72.3639) < 0.01
    # Name-matched cities keep their dataset point (the catalog itself has a
    # few misplaced entries, e.g. Larkana).
    assert _catalog_coordinates("Larkana", 27.557, 68.225) == (27.557, 68.225)


def test_live_river_level_follows_live_rain():
    from services.flood_lstm_service import _live_river_level

    dry = _live_river_level(0.0)
    light = _live_river_level(10.0)
    heavy = _live_river_level(200.0)
    assert dry == 0.3
    assert dry < light < heavy
    assert heavy <= 9.94


def test_what_if_is_weather_only():
    from services.flood_lstm_service import predict_what_if

    result = predict_what_if(60.0, 2.0, month=12)
    scenario = result["scenario"]
    assert scenario["mode"] == "weather_only"
    assert scenario["steps"] == 14
    assert scenario["feature_row"][0] == 60.0
    assert scenario["feature_row"][1] == 2.0
    # Location is the dataset average, not any single city.
    assert 29.0 < scenario["latitude_used"] < 32.0
    assert 69.0 < scenario["longitude_used"] < 72.0
    assert 0.0 <= result["prediction"]["flood_probability"] <= 1.0


def test_what_if_flags_extrapolation():
    from services.flood_lstm_service import predict_what_if

    result = predict_what_if(300.0, 10.0, month=12)
    notes = " ".join(result["scenario"]["notes"])
    assert "above the training maximum" in notes
    assert result["prediction"]["flood_probability"] >= 0.5
    assert result["prediction"]["flood_predicted"] is True


def test_api_what_if():
    second = asyncio.run(_request("POST", "/api/flood-lstm/what-if", json={"rainfall_mm": 60, "river_level_m": 2}))
    assert second.status_code == 200
    body = second.json()
    assert body["scenario"]["mode"] == "weather_only"
    assert "prediction" in body

    heavy = asyncio.run(_request("POST", "/api/flood-lstm/what-if", json={"rainfall_mm": 60, "river_level_m": 100}))
    light = asyncio.run(_request("POST", "/api/flood-lstm/what-if", json={"rainfall_mm": 4, "river_level_m": 1}))
    assert heavy.status_code == 200 and light.status_code == 200
    heavy_body = heavy.json()
    assert heavy_body["prediction"]["flood_probability"] > light.json()["prediction"]["flood_probability"]
    assert heavy_body["prediction"]["flood_predicted"] is True
    assert any("above the training maximum" in note for note in heavy_body["scenario"]["notes"])

    bad = asyncio.run(_request("POST", "/api/flood-lstm/what-if", json={"rainfall_mm": -1, "river_level_m": 1}))
    assert bad.status_code == 422
