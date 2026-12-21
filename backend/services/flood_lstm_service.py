"""LSTM flood risk inference service.

Loads the verified Flood LSTM artifacts, builds genuine per-city chronological
sequences from the flood dataset, and serves predictions. Predictions describe
the flood outcome of the next observed record for the selected city, not the
next calendar day.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import date
from pathlib import Path
from typing import Optional

import joblib
import numpy as np
import pandas as pd

ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "ml" / "artifacts" / "flood_lstm"
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_PATH = REPO_ROOT / "datasets" / "pakistan_flood_dataset_2020_2025 (1).csv"

FEATURE_COLUMNS = [
    "rainfall_mm",
    "river_level_m",
    "latitude",
    "longitude",
    "days_since_previous",
    "month_sin",
    "month_cos",
]
MIN_HISTORY = 14

_bundle_lock = threading.Lock()
_data_lock = threading.Lock()
_threshold_lock = threading.Lock()
_bundle: Optional[dict] = None
_history_cache: Optional[pd.DataFrame] = None
_threshold_cache: Optional[dict] = None

logger = logging.getLogger("disasterguard.flood_lstm")


def _validate_artifacts() -> None:
    required = [
        "flood_lstm.keras",
        "scaler.joblib",
        "feature_schema.json",
        "model_metadata.json",
        "evaluation_metrics.json",
    ]
    missing = [name for name in required if not (ARTIFACT_DIR / name).exists()]
    if missing:
        raise FileNotFoundError(
            f"Flood LSTM artifacts missing: {', '.join(missing)} in {ARTIFACT_DIR}"
        )


def _load_bundle() -> dict:
    global _bundle
    if _bundle is None:
        with _bundle_lock:
            if _bundle is None:
                _validate_artifacts()
                import tensorflow as tf

                logger.info("Loading Flood LSTM artifacts from %s", ARTIFACT_DIR)
                model = tf.keras.models.load_model(ARTIFACT_DIR / "flood_lstm.keras")
                scaler = joblib.load(ARTIFACT_DIR / "scaler.joblib")
                features = json.loads((ARTIFACT_DIR / "feature_schema.json").read_text())
                metadata = json.loads((ARTIFACT_DIR / "model_metadata.json").read_text())

                if list(features) != FEATURE_COLUMNS:
                    raise ValueError(
                        "feature_schema.json does not match the expected Flood LSTM features. "
                        f"Expected {FEATURE_COLUMNS}, got {features}"
                    )
                if metadata.get("features") and list(metadata["features"]) != FEATURE_COLUMNS:
                    raise ValueError("model_metadata.json feature order does not match schema.")
                if int(metadata.get("lookback", 0)) != MIN_HISTORY:
                    raise ValueError(
                        f"Unsupported lookback {metadata.get('lookback')}; expected {MIN_HISTORY}."
                    )
                if not hasattr(scaler, "transform"):
                    raise ValueError("Loaded scaler does not expose transform().")

                _bundle = {
                    "model": model,
                    "scaler": scaler,
                    "features": features,
                    "metadata": metadata,
                }
                logger.info(
                    "Flood LSTM loaded: version=%s lookback=%s threshold=%s",
                    metadata["model_version"],
                    metadata["lookback"],
                    metadata.get("threshold", 0.5),
                )
    return _bundle


def preload_model() -> dict:
    """Load artifacts during application startup. Raises on failure."""
    return _load_bundle()


def _f1_optimal_threshold(probabilities: np.ndarray, labels: np.ndarray) -> dict:
    """Pick the probability cutoff with the best F1 against flood labels."""
    best = {"threshold": 0.5, "f1": 0.0}
    for candidate in np.round(np.arange(0.05, 0.96, 0.01), 2):
        predicted = probabilities >= candidate
        tp = float(np.sum(predicted & (labels == 1)))
        fp = float(np.sum(predicted & (labels == 0)))
        fn = float(np.sum(~predicted & (labels == 1)))
        if tp == 0:
            continue
        precision = tp / (tp + fp)
        recall = tp / (tp + fn)
        f1 = 0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall)
        if f1 > best["f1"]:
            best = {"threshold": float(candidate), "f1": float(f1)}
    return best


def overall_threshold() -> dict:
    """Overall decision threshold learned from the historical dataset.

    Runs the trained model over every historical sequence and keeps the
    probability cutoff with the best F1 against the recorded flood labels.
    The result is cached for the process lifetime and is what live predictions
    are classified against.
    """
    global _threshold_cache
    if _threshold_cache is not None:
        return _threshold_cache
    with _threshold_lock:
        if _threshold_cache is not None:
            return _threshold_cache
        bundle = _load_bundle()
        df = _load_history()
        sequences = []
        labels = []
        for _, group in df.groupby("city"):
            group = group.sort_values("date")
            values = group[FEATURE_COLUMNS].to_numpy(dtype=float)
            flooded = group["flood_occurred"].to_numpy(dtype=int)
            for index in range(MIN_HISTORY, len(group)):
                sequences.append(values[index - MIN_HISTORY:index])
                labels.append(flooded[index])
        result = {
            "threshold": float(bundle["metadata"].get("threshold", 0.5)),
            "f1": None,
            "samples": len(labels),
            "source": "model_metadata",
        }
        if sequences:
            x = np.asarray(sequences, dtype=float)
            flat = bundle["scaler"].transform(x.reshape(-1, x.shape[2]))
            probabilities = bundle["model"].predict(flat.reshape(x.shape), verbose=0).ravel()
            fitted = _f1_optimal_threshold(probabilities, np.asarray(labels, dtype=int))
            result.update({"threshold": fitted["threshold"], "f1": fitted["f1"], "source": "historical_dataset"})
        _threshold_cache = result
        logger.info("Overall flood threshold from history: %s", _threshold_cache)
    return _threshold_cache


def _risk_level(probability: float, threshold: float = 0.5) -> str:
    """Risk level relative to the overall decision threshold.

    At the default 0.5 threshold the bands are the familiar
    0.25 / 0.50 / 0.75 boundaries.
    """
    threshold = float(threshold)
    if probability >= threshold * 1.5:
        return "extreme"
    if probability >= threshold:
        return "high"
    if probability >= threshold * 0.5:
        return "moderate"
    return "low"


def _classify_probability(probability: float, threshold: float) -> dict:
    probability = float(probability)
    if not np.isfinite(probability) or probability < 0.0 or probability > 1.0:
        raise ValueError("Model returned an invalid probability.")
    return {
        "flood_probability": round(probability, 4),
        "flood_predicted": bool(probability >= threshold),
        "risk_score": int(round(probability * 100)),
        "risk_level": _risk_level(probability, threshold),
        "threshold_used": threshold,
    }


def _load_history() -> pd.DataFrame:
    global _history_cache
    if _history_cache is None:
        with _data_lock:
            if _history_cache is None:
                if not DATA_PATH.exists():
                    raise FileNotFoundError(f"Flood dataset not found at {DATA_PATH}")
                df = pd.read_csv(DATA_PATH)
                required = {"date", "city", "latitude", "longitude", "rainfall_mm", "river_level_m", "flood_occurred"}
                missing = required - set(df.columns)
                if missing:
                    raise ValueError(f"Flood dataset is missing columns: {sorted(missing)}")
                df["date"] = pd.to_datetime(df["date"], errors="coerce")
                df = df.dropna(subset=["date", "city", "latitude", "longitude", "rainfall_mm", "river_level_m"])
                # Same aggregation as training: mean weather/coords, max flood label.
                agg = df.groupby(["city", "date"], as_index=False).agg(
                    {
                        "latitude": "first",
                        "longitude": "first",
                        "rainfall_mm": "mean",
                        "river_level_m": "mean",
                        "flood_occurred": "max",
                    }
                )
                agg = agg.sort_values(["city", "date"]).reset_index(drop=True)
                agg["days_since_previous"] = (
                    agg.groupby("city")["date"].diff().dt.days.fillna(0).astype(float)
                )
                month = agg["date"].dt.month
                agg["month_sin"] = np.sin(2 * np.pi * month / 12.0)
                agg["month_cos"] = np.cos(2 * np.pi * month / 12.0)
                _history_cache = agg
                logger.info("Flood history loaded: %s records across %s cities", len(agg), agg["city"].nunique())
    return _history_cache


def _normalize_city(city: str) -> str:
    text = str(city or "").strip()
    if not text:
        raise ValueError("City is required.")
    base = text.split(",")[0].strip().lower()
    df = _load_history()
    lookup = {str(name).strip().lower(): str(name) for name in df["city"].unique()}
    if base in lookup:
        return lookup[base]
    raise ValueError(
        f"No historical flood data for '{city}'. Supported cities: {', '.join(sorted(lookup.values()))}"
    )


def _prepare_city_history(city: str):
    bundle = _load_bundle()
    canonical = _normalize_city(city)
    df = _load_history()
    city_df = df[df["city"] == canonical].sort_values("date").reset_index(drop=True)
    if len(city_df) < MIN_HISTORY:
        raise ValueError(
            f"Insufficient history for {canonical}: need {MIN_HISTORY} observations, "
            f"found {len(city_df)}."
        )
    features = bundle["features"]
    window = city_df[features].tail(MIN_HISTORY)
    if not np.isfinite(window.to_numpy(dtype=float)).all():
        raise ValueError(f"Non-numeric or missing values in the latest history for {canonical}.")
    last = city_df.iloc[-1]
    return window.to_numpy(dtype=float), last, canonical


def _predict_array(sequence: np.ndarray, threshold: Optional[float] = None) -> dict:
    bundle = _load_bundle()
    features = bundle["features"]
    if sequence.ndim != 2 or sequence.shape[1] != len(features):
        raise ValueError(f"Expected shape (timesteps, {len(features)}), got {sequence.shape}")
    lookback = int(bundle["metadata"]["lookback"])
    if sequence.shape[0] != lookback:
        raise ValueError(f"Expected {lookback} timesteps, got {sequence.shape[0]}")
    if not np.isfinite(sequence).all():
        raise ValueError("Sequence contains non-numeric or missing values.")
    flat = bundle["scaler"].transform(sequence)
    x = flat.reshape(1, lookback, len(features))
    probability = float(bundle["model"].predict(x, verbose=0).ravel()[0])
    if threshold is None:
        threshold = float(bundle["metadata"].get("threshold", 0.5))
    threshold = float(threshold)
    return {
        "success": True,
        "model": {
            "name": bundle["metadata"]["model_name"],
            "version": bundle["metadata"]["model_version"],
            "lookback": lookback,
            "prediction_horizon": bundle["metadata"].get("prediction_horizon"),
        },
        "prediction": _classify_probability(probability, threshold),
    }


def predict_sequence(sequence, user_id=None):
    try:
        arr = np.asarray(sequence, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError("Sequence must contain numeric values.") from exc
    result = _predict_array(arr)
    _store_prediction(result, user_id=user_id)
    return result


def _scenario_defaults() -> dict:
    """Dataset-level defaults used by the weather-only what-if scenario."""
    df = _load_history()
    gaps = df.loc[df["days_since_previous"] > 0, "days_since_previous"]
    median_gap = float(gaps.median()) if len(gaps) else 21.0
    return {
        "latitude": float(df["latitude"].mean()),
        "longitude": float(df["longitude"].mean()),
        "days_since_previous": max(1.0, float(round(median_gap))),
        "max_rainfall_mm": float(df["rainfall_mm"].max()),
        "max_river_level_m": float(df["river_level_m"].max()),
    }


def predict_what_if(rainfall_mm: float, river_level_m: float, month: Optional[int] = None) -> dict:
    """Weather-only LSTM flood simulation for user-entered rain and river level.

    The 14-step sequence uses the user's rainfall and river level only. The
    location features are the dataset averages and the spacing is the dataset's
    median observation gap, so the prediction is not driven by one city's
    location prior or by old flood events in its history.
    """
    try:
        rain = float(rainfall_mm)
        river = float(river_level_m)
    except (TypeError, ValueError) as exc:
        raise ValueError("Rainfall and river level must be numeric.") from exc
    if not np.isfinite(rain) or not np.isfinite(river):
        raise ValueError("Rainfall and river level must be finite numbers.")
    if rain < 0 or river < 0:
        raise ValueError("Rainfall and river level cannot be negative.")
    if rain > 100000:
        raise ValueError("Rainfall must be 100000 mm or less.")
    if river > 100000:
        raise ValueError("River level must be 100000 m or less.")

    defaults = _scenario_defaults()
    scenario_month = int(month) if month is not None else int(pd.Timestamp.utcnow().month)
    if scenario_month < 1 or scenario_month > 12:
        raise ValueError("Month must be between 1 and 12.")
    month_sin = float(np.sin(2 * np.pi * scenario_month / 12.0))
    month_cos = float(np.cos(2 * np.pi * scenario_month / 12.0))

    feature_row = [
        rain,
        river,
        defaults["latitude"],
        defaults["longitude"],
        defaults["days_since_previous"],
        month_sin,
        month_cos,
    ]
    sequence = np.tile(np.asarray(feature_row, dtype=float), (MIN_HISTORY, 1))
    result = _predict_array(sequence)

    notes = []
    if rain > defaults["max_rainfall_mm"]:
        notes.append(
            f"Rainfall {rain:g} mm is above the training maximum "
            f"({defaults['max_rainfall_mm']:.1f} mm); this result is an extrapolation."
        )
    if river > defaults["max_river_level_m"]:
        notes.append(
            f"River level {river:g} m is above the training maximum "
            f"({defaults['max_river_level_m']:.2f} m); this result is an extrapolation."
        )

    result["scenario"] = {
        "mode": "weather_only",
        "rainfall_mm": rain,
        "river_level_m": river,
        "month": scenario_month,
        "steps": MIN_HISTORY,
        "latitude_used": round(defaults["latitude"], 4),
        "longitude_used": round(defaults["longitude"], 4),
        "days_since_previous_used": defaults["days_since_previous"],
        "training_max_rainfall_mm": round(defaults["max_rainfall_mm"], 2),
        "training_max_river_level_m": round(defaults["max_river_level_m"], 2),
        "feature_row": [round(value, 4) for value in feature_row],
        "notes": notes,
        "summary": (
            "Weather-only scenario: uses the entered rainfall and river level "
            "with the dataset's average location and median observation gap. "
            "City history and location are not used."
        ),
    }
    return result


def _observation_payload(last: pd.Series) -> dict:
    return {
        "date": str(pd.Timestamp(last["date"]).date()),
        "latitude": float(last["latitude"]),
        "longitude": float(last["longitude"]),
        "rainfall_mm": round(float(last["rainfall_mm"]), 2),
        "river_level_m": round(float(last["river_level_m"]), 2),
        "flood_occurred": bool(int(last["flood_occurred"])),
    }


def predict_by_city(city: str, user_id=None):
    seq, last, canonical = _prepare_city_history(city)
    result = _predict_array(seq)
    result["city"] = canonical
    result["location"] = {"city": canonical, "latitude": float(last["latitude"]), "longitude": float(last["longitude"])}
    result["observation"] = _observation_payload(last)
    result["last_observation_date"] = result["observation"]["date"]
    result["prediction_horizon"] = "next observed record for this city"
    result["prediction_timestamp"] = pd.Timestamp.utcnow().isoformat()
    result["data_source"] = "historical_dataset"
    _store_prediction(result, user_id=user_id)
    return result


def _live_river_level(effective_rain: float) -> float:
    """River level estimate from live rainfall (no live gauge API exists).

    A typical low-flow level plus a bounded rainfall-driven rise. Historical
    observations are not injected here, so dry weather cannot inherit a flood
    level from an old dataset record.
    """
    return float(np.clip(0.3 + max(float(effective_rain), 0.0) * 0.02, 0.3, 9.94))


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    d_phi = np.radians(lat2 - lat1)
    d_lambda = np.radians(lon2 - lon1)
    a = np.sin(d_phi / 2) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(d_lambda / 2) ** 2
    return float(2 * radius * np.arcsin(np.sqrt(a)))


def _catalog_coordinates(city: str, latitude: float, longitude: float):
    """City-centre coordinates from the app catalog for live weather lookups.

    The flood dataset sometimes stores a point far from the actual city (e.g.
    Swat is a mountain point 50 km from Mingora, where it snows instead of
    raining in the valley). When the catalog has no entry for the city name, use
    the nearest catalog city if it is reasonably close. Name-matched cities keep
    the dataset point, which is more accurate than some catalog entries.
    """
    try:
        from utils.helpers import PAKISTAN_CITIES, find_pakistan_city
    except ImportError:  # pragma: no cover - package-style import
        from backend.utils.helpers import PAKISTAN_CITIES, find_pakistan_city
    if find_pakistan_city(city):
        return latitude, longitude
    nearest = None
    nearest_km = None
    for candidate in PAKISTAN_CITIES:
        distance = _haversine_km(latitude, longitude, candidate["lat"], candidate["lng"])
        if nearest_km is None or distance < nearest_km:
            nearest, nearest_km = candidate, distance
    if nearest is not None and nearest_km is not None and nearest_km <= 60.0:
        return float(nearest["lat"]), float(nearest["lng"])
    return latitude, longitude


def _resolve_live_city(city: str):
    """Resolve a city for live prediction: dataset first, then the app catalog.

    Returns (canonical_name, latitude, longitude, city_df_or_None, last_row_or_None).
    Live prediction only needs coordinates, so any city in the app's Pakistan
    city catalog (e.g. Islamabad) works even without flood dataset history.
    """
    text = str(city or "").strip()
    if not text:
        raise ValueError("City is required.")
    base = text.split(",")[0].strip()
    df = _load_history()
    lookup = {str(name).strip().lower(): str(name) for name in df["city"].unique()}
    canonical = lookup.get(base.lower())
    if canonical:
        city_df = df[df["city"] == canonical].sort_values("date").reset_index(drop=True)
        last = city_df.iloc[-1]
        latitude = float(last["latitude"])
        longitude = float(last["longitude"])
        latitude, longitude = _catalog_coordinates(canonical, latitude, longitude)
        return canonical, latitude, longitude, city_df, last
    try:
        from utils.helpers import find_pakistan_city
    except ImportError:  # pragma: no cover - package-style import
        from backend.utils.helpers import find_pakistan_city
    match = find_pakistan_city(base)
    if match:
        return match["name"], float(match["lat"]), float(match["lng"]), None, None
    try:
        from services.weather_service import geocode_city
    except ImportError:  # pragma: no cover - package-style import
        from backend.services.weather_service import geocode_city
    found = geocode_city(base)
    if found:
        return found["name"], float(found["lat"]), float(found["lon"]), None, None
    raise ValueError(f"Unknown city '{city}'. Use a Pakistan city name such as Islamabad, Karachi or Lahore.")


def _live_weather_for(latitude: float, longitude: float) -> dict:
    try:
        from services.weather_service import get_live_rainfall
    except ImportError:  # pragma: no cover - package-style import
        try:
            from backend.services.weather_service import get_live_rainfall
        except ImportError:
            return {"available": False, "reason": "weather service unavailable"}
    try:
        return get_live_rainfall(latitude, longitude)
    except Exception as exc:  # pragma: no cover - network must never break inference
        logger.warning("Live weather lookup failed for %s,%s: %s", latitude, longitude, exc)
        return {"available": False, "reason": str(exc)}


def predict_by_city_live(city: str, user_id=None):
    """Predict flood risk for the current live conditions.

    The 14-step input window is built entirely from the live OpenWeather data
    (current rain + 24h forecast, a river level estimated from that rain, city
    coordinates and today's month), and the probability is classified against
    the overall threshold learned from the historical dataset. The LSTM keeps
    everything it learned in training; no stale historical observation is fed
    in as if it were yesterday's weather.
    """
    bundle = _load_bundle()
    canonical, latitude, longitude, _, _ = _resolve_live_city(city)
    live = _live_weather_for(latitude, longitude)

    if not live.get("available"):
        raise ValueError(
            f"Live weather data is unavailable for {canonical}: {live.get('reason', 'OpenWeather request failed')}."
        )

    effective_rain = float(live.get("rainfall_mm") or 0.0)
    forecast_rain = float(live.get("forecast_24h_mm") or 0.0)
    today = pd.Timestamp.utcnow().normalize().tz_localize(None)
    live_river = _live_river_level(effective_rain)
    month = int(today.month)
    live_row = np.array(
        [
            effective_rain,
            live_river,
            latitude,
            longitude,
            1.0,
            np.sin(2 * np.pi * month / 12.0),
            np.cos(2 * np.pi * month / 12.0),
        ],
        dtype=float,
    )
    lookback = int(bundle["metadata"]["lookback"])
    overall = overall_threshold()
    result = _predict_array(np.vstack([live_row] * lookback), threshold=overall["threshold"])
    result["decision_threshold"] = {
        "value": overall["threshold"],
        "source": overall["source"],
        "f1": overall["f1"],
    }
    result["input_mode"] = "live_only"
    result["city"] = canonical
    result["location"] = {"city": canonical, "latitude": latitude, "longitude": longitude}
    result["observation"] = {
        "date": str(today.date()),
        "latitude": latitude,
        "longitude": longitude,
        "rainfall_mm": round(effective_rain, 2),
        "rain_last_hour_mm": round(float(live.get("rain_last_hour_mm") or 0.0), 2),
        "forecast_24h_mm": round(forecast_rain, 2),
        "river_level_m": round(live_river, 2),
        "river_estimated": True,
        "flood_occurred": None,
    }
    result["live_weather"] = live
    result["last_observation_date"] = str(today.date())
    result["prediction_horizon"] = "next step after the live observation (live OpenWeather data)"
    result["prediction_timestamp"] = pd.Timestamp.utcnow().isoformat()
    result["data_source"] = "live_weather"
    _store_prediction(result, user_id=user_id)
    return result


def predict_by_city_auto(city: str, live: bool = False, user_id=None):
    """Dispatch to the live-weather prediction or the pure historical one."""
    if live:
        return predict_by_city_live(city, user_id=user_id)
    return predict_by_city(city, user_id=user_id)


def _store_prediction(result: dict, user_id=None) -> None:
    try:
        from database.db_flood_lstm import save_flood_lstm_prediction
    except ImportError:
        try:
            from backend.database.db_flood_lstm import save_flood_lstm_prediction
        except ImportError:
            return
    try:
        save_flood_lstm_prediction(result, user_id=user_id)
    except Exception as exc:  # pragma: no cover - persistence must never break inference
        logger.warning("Flood LSTM prediction persistence failed: %s", exc)


def model_info():
    bundle = _load_bundle()
    meta = bundle["metadata"]
    metrics = meta.get("metrics", {})
    return {
        "success": True,
        "model": {
            "name": meta["model_name"],
            "type": "LSTM",
            "version": meta["model_version"],
            "framework": meta["framework"],
            "framework_version": meta.get("framework_version"),
            "lookback": meta["lookback"],
            "feature_count": len(bundle["features"]),
            "features": bundle["features"],
            "threshold": meta.get("threshold", 0.5),
            "prediction_horizon": meta.get("prediction_horizon"),
            "trained_at": meta.get("trained_at"),
        },
        "metrics": metrics,
        "training": meta.get("split", {}),
        "artifact_status": {
            "model": (ARTIFACT_DIR / "flood_lstm.keras").exists(),
            "scaler": (ARTIFACT_DIR / "scaler.joblib").exists(),
            "evaluation_metrics": (ARTIFACT_DIR / "evaluation_metrics.json").exists(),
        },
    }


def list_cities():
    df = _load_history()
    rows = []
    for city, group in df.groupby("city"):
        group = group.sort_values("date")
        rows.append(
            {
                "city": str(city),
                "province": None,
                "records": int(len(group)),
                "min_date": str(group["date"].min().date()),
                "max_date": str(group["date"].max().date()),
                "latitude": float(group["latitude"].iloc[-1]),
                "longitude": float(group["longitude"].iloc[-1]),
                "history_available": bool(len(group) >= MIN_HISTORY),
                "required_records": MIN_HISTORY,
            }
        )
    return {
        "success": True,
        "lookback": MIN_HISTORY,
        "cities": sorted(rows, key=lambda row: row["city"]),
    }


def get_city_history(city: str, limit: int = 10):
    canonical = _normalize_city(city)
    df = _load_history()
    city_df = df[df["city"] == canonical].sort_values("date", ascending=False).head(max(1, min(limit, 100)))
    records = []
    for _, row in city_df.iterrows():
        records.append(
            {
                "date": str(pd.Timestamp(row["date"]).date()),
                "city": canonical,
                "rainfall_mm": round(float(row["rainfall_mm"]), 2),
                "river_level_m": round(float(row["river_level_m"]), 2),
                "flood_occurred": bool(int(row["flood_occurred"])),
                "latitude": float(row["latitude"]),
                "longitude": float(row["longitude"]),
            }
        )
    return {"success": True, "city": canonical, "records": records, "count": len(records)}


def overview(limit: int = 50, live: bool = False):
    df = _load_history()
    cities = sorted(df["city"].unique())
    predictions = []
    if live:
        from concurrent.futures import ThreadPoolExecutor

        def _one(city):
            try:
                return predict_by_city_live(city)
            except Exception:  # unavailable live weather must not break the map
                return None

        with ThreadPoolExecutor(max_workers=4) as executor:
            predictions = [p for p in executor.map(_one, cities) if p]
    else:
        for city in cities:
            try:
                predictions.append(predict_by_city(city))
            except ValueError:
                continue
    results = []
    for prediction in predictions:
        results.append(
            {
                "city": prediction["city"],
                "latitude": prediction["location"]["latitude"],
                "longitude": prediction["location"]["longitude"],
                "probability": prediction["prediction"]["flood_probability"],
                "risk_level": prediction["prediction"]["risk_level"],
                "predicted": prediction["prediction"]["flood_predicted"],
                "rainfall_mm": prediction["observation"]["rainfall_mm"],
                "river_level_m": prediction["observation"]["river_level_m"],
                "last_observation_date": prediction["last_observation_date"],
                "data_source": prediction.get("data_source", "historical_dataset"),
            }
        )
    results = sorted(results, key=lambda row: row["probability"], reverse=True)[: max(1, min(limit, 200))]
    return {"success": True, "model": "flood_lstm", "live": live, "cities": results, "count": len(results)}
