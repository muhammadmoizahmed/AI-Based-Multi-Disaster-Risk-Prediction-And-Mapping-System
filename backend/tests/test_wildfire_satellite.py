"""Tests for live satellite imagery helpers and /api/wildfire satellite endpoints."""

import asyncio
import base64
import io
import math
from contextlib import contextmanager

import numpy as np
import pytest
from PIL import Image

from main import app
from services import wildfire_satellite as sat


def _make_png(color=(35, 110, 55), size=(96, 96)) -> bytes:
    rng = np.random.default_rng(1)
    base = np.zeros((size[1], size[0], 3), dtype=np.int16)
    base[:, :] = color
    base = np.clip(base + rng.integers(-12, 12, size=base.shape), 0, 255).astype(np.uint8)
    buffer = io.BytesIO()
    Image.fromarray(base, mode="RGB").save(buffer, format="PNG")
    return buffer.getvalue()


async def _request(method, path, **kwargs):
    from httpx import ASGITransport, AsyncClient

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(method, path, **kwargs)


@pytest.fixture(autouse=True)
def _clear_tile_cache():
    with sat._tile_cache_lock:
        sat._tile_cache.clear()
    yield
    with sat._tile_cache_lock:
        sat._tile_cache.clear()


# ---------------------------------------------------------------------------
# Tile math + imagery fetch
# ---------------------------------------------------------------------------


def test_tile_math_roundtrip():
    for lat, lon, zoom in [(31.418, 73.079, 14), (-33.87, 151.21, 12), (60.0, -120.0, 10)]:
        px, py = sat.lonlat_to_world_px(lat, lon, zoom)
        back_lat, back_lon = sat.world_px_to_lonlat(px, py, zoom)
        assert back_lat == pytest.approx(lat, abs=1e-6)
        assert back_lon == pytest.approx(lon, abs=1e-6)

    assert sat.zoom_for_patch(31.418, 2.5) == 14
    assert sat.zoom_for_patch(31.418, 1.0) == 15
    assert sat.zoom_for_patch(31.418, 10.0) == 12
    assert 8 <= sat.zoom_for_patch(0.0, 20.0) <= 18


def test_tile_layout_covers_patch():
    layout = sat.tile_layout(31.418, 73.079, 14)
    assert 0 <= layout["crop_x"] < 256
    assert 0 <= layout["crop_y"] < 256
    assert 1 <= len(layout["tile_columns"]) <= 2
    assert 1 <= len(layout["tile_rows"]) <= 2
    bbox = layout["bbox"]
    assert bbox["south"] < 31.418 < bbox["north"]
    assert bbox["west"] < 73.079 < bbox["east"]


def test_fetch_imagery_patch_stitches_tiles(monkeypatch):
    calls = []

    def fake_tile(zoom, x, y, timeout=15.0):
        calls.append((zoom, x, y))
        return Image.new("RGB", (256, 256), ((x * 31) % 256, (y * 47) % 256, zoom * 9 % 256))

    monkeypatch.setattr(sat, "_fetch_tile", fake_tile)
    patch = sat.fetch_imagery_patch(31.418, 73.079, patch_km=2.5)
    meta = patch["metadata"]
    assert patch["image_bytes"][:8] == b"\x89PNG\r\n\x1a\n"
    with Image.open(io.BytesIO(patch["image_bytes"])) as image:
        image.load()
        assert image.size == (256, 256)
        assert image.mode == "RGB"
    assert meta["source"] == sat.ESRI_SOURCE
    assert meta["source_label"] == "Esri World Imagery"
    assert meta["zoom"] == 14
    assert meta["patch_km"] == 2.5
    assert meta["patch_width_px"] == 256
    assert meta["filename"] == "satellite_31.4180_73.0790_z14.png"
    assert meta["bbox"]["south"] < 31.418 < meta["bbox"]["north"]
    assert 1 <= meta["tiles_fetched"] <= 4
    assert len(calls) == meta["tiles_fetched"]
    assert "Esri" in meta["attribution"]


def test_tile_cache_avoids_refetch(monkeypatch):
    tile_bytes = io.BytesIO()
    Image.new("RGB", (256, 256), (40, 90, 150)).save(tile_bytes, format="JPEG")
    requests_seen = []

    class FakeTileResponse:
        content = tile_bytes.getvalue()
        headers = {"Content-Type": "image/jpeg"}

        def raise_for_status(self):
            return None

    class FakeSession:
        def get(self, url, timeout=None):
            requests_seen.append(url)
            return FakeTileResponse()

    monkeypatch.setattr(sat, "_session", lambda: FakeSession())
    first = sat._fetch_tile(14, 11517, 6684)
    second = sat._fetch_tile(14, 11517, 6684)
    assert first is second
    assert len(requests_seen) == 1
    assert len(sat._tile_cache) == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"lat": 95.0, "lon": 73.0},
        {"lat": 31.0, "lon": 200.0},
        {"lat": float("nan"), "lon": 73.0},
        {"lat": 31.0, "lon": 73.0, "patch_km": 0.1},
        {"lat": 31.0, "lon": 73.0, "patch_km": 50.0},
        {"lat": 31.0, "lon": 73.0, "zoom": 4},
        {"lat": 31.0, "lon": 73.0, "zoom": 20},
    ],
)
def test_fetch_imagery_patch_validation(kwargs):
    with pytest.raises(ValueError):
        sat.fetch_imagery_patch(**kwargs)


def test_fetch_imagery_patch_upstream_error(monkeypatch):
    def broken_tile(zoom, x, y, timeout=15.0):
        raise sat.SatelliteUpstreamError("tile server down")

    monkeypatch.setattr(sat, "_fetch_tile", broken_tile)
    with pytest.raises(sat.SatelliteUpstreamError, match="tile server down"):
        sat.fetch_imagery_patch(31.418, 73.079, patch_km=2.5)


# ---------------------------------------------------------------------------
# Geocoding + EONET parsing
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_geocode_place(monkeypatch):
    requests_seen = []

    class FakeSession:
        def get(self, url, params=None, timeout=None):
            requests_seen.append((url, params))
            return _FakeResponse(
                [
                    {"lat": "31.565682", "lon": "74.314183", "display_name": "Lahore, Punjab, Pakistan", "type": "city"},
                    {"lat": "bad", "lon": "1.0", "display_name": "Broken"},
                ]
            )

    monkeypatch.setattr(sat, "_session", lambda: FakeSession())
    with sat._geocode_cache_lock:
        sat._geocode_cache.clear()
    results = sat.geocode_place("Lahore, Punjab")
    assert len(results) == 1
    assert results[0]["short_name"] == "Lahore"
    assert results[0]["latitude"] == pytest.approx(31.565682)
    assert results[0]["longitude"] == pytest.approx(74.314183)
    assert requests_seen[0][1]["q"] == "Lahore, Punjab"
    assert requests_seen[0][1]["countrycodes"] == "pk"

    # Cached result does not hit the upstream again.
    sat.geocode_place("Lahore, Punjab")
    assert len(requests_seen) == 1

    with pytest.raises(ValueError):
        sat.geocode_place("x")


def test_parse_eonet_events():
    payload = {
        "events": [
            {
                "id": "EONET_1",
                "title": "Old Fire",
                "categories": [{"title": "Wildfires"}],
                "sources": [{"id": "IRWIN", "url": "https://example.test/1"}],
                "geometry": [
                    {
                        "date": "2026-12-01T00:00:00Z",
                        "type": "Point",
                        "coordinates": [-115.0, 33.0],
                        "magnitudes": [{"value": 500, "unit": "acres"}],
                    }
                ],
            },
            {
                "id": "EONET_2",
                "title": "New Polygon Fire",
                "geometry": [
                    {
                        "date": "2026-12-10T00:00:00Z",
                        "type": "Polygon",
                        "coordinates": [[[-93.9, 29.6], [-93.8, 29.7], [-93.85, 29.65], [-93.9, 29.6]]],
                    }
                ],
            },
            {"id": "EONET_3", "title": "No geometry", "geometry": []},
            {"id": "EONET_4", "title": "Out of range", "geometry": [{"date": "2026-12-11T00:00:00Z", "coordinates": [0, 95]}]},
        ]
    }
    events = sat._parse_eonet_events(payload)
    assert [event["id"] for event in events] == ["EONET_2", "EONET_1"]
    assert events[0]["latitude"] == pytest.approx(29.6)
    assert events[0]["longitude"] == pytest.approx(-93.9)
    assert events[1]["magnitude"] == {"value": 500, "unit": "acres"}
    assert events[1]["source"] == "IRWIN"


def test_parse_eonet_events_pakistan_only():
    payload = {
        "events": [
            {
                "id": "PK_FIRE",
                "title": "Margalla Hills Fire",
                "geometry": [
                    {
                        "date": "2026-12-12T00:00:00Z",
                        "coordinates": [73.1, 33.75],
                    }
                ],
            },
            {
                "id": "US_FIRE",
                "title": "Texas Fire",
                "geometry": [
                    {
                        "date": "2026-12-11T00:00:00Z",
                        "coordinates": [-93.9, 29.6],
                    }
                ],
            },
        ]
    }
    events = sat._parse_eonet_events(payload, bbox=sat.PAKISTAN_BBOX)
    assert [event["id"] for event in events] == ["PK_FIRE"]
    assert events[0]["latitude"] == pytest.approx(33.75)
    assert events[0]["longitude"] == pytest.approx(73.1)


def test_fetch_active_fire_events_filters_pakistan(monkeypatch):
    seen = {}

    class FakeSession:
        def get(self, url, params=None, timeout=None):
            seen.update(params or {})
            return _FakeResponse(
                {
                    "events": [
                        {
                            "id": "PK_FIRE",
                            "title": "Pakistan Fire",
                            "geometry": [{"date": "2026-12-12T00:00:00Z", "coordinates": [74.3, 31.5]}],
                        },
                        {
                            "id": "US_FIRE",
                            "title": "Texas Fire",
                            "geometry": [{"date": "2026-12-11T00:00:00Z", "coordinates": [-93.9, 29.6]}],
                        },
                    ]
                }
            )

    monkeypatch.setattr(sat, "_session", lambda: FakeSession())
    with sat._events_cache_lock:
        sat._events_cache.clear()
    payload = sat.fetch_active_fire_events(limit=5, days=60)
    assert seen["limit"] == 1000
    assert payload["country"] == "Pakistan"
    assert payload["count"] == 1
    assert [event["id"] for event in payload["events"]] == ["PK_FIRE"]


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------


def test_api_satellite_patch(monkeypatch):
    png = _make_png()

    def fake_fetch(lat, lon, patch_km=2.5, zoom=None, timeout=15.0):
        return {
            "image_bytes": png,
            "metadata": {
                "filename": "satellite_31.4180_73.0790_z14.png",
                "source": sat.ESRI_SOURCE,
                "source_label": sat.ESRI_SOURCE_LABEL,
                "attribution": sat.ESRI_ATTRIBUTION,
                "latitude": lat,
                "longitude": lon,
                "zoom": 14,
                "patch_km": patch_km,
                "actual_patch_km": 2.09,
                "ground_resolution_m": 8.15,
                "patch_width_px": 256,
                "patch_height_px": 256,
                "bbox": {"north": 31.43, "south": 31.41, "west": 73.06, "east": 73.10},
                "tiles_fetched": 4,
                "fetched_at": "2026-12-21T00:00:00+00:00",
            },
        }

    monkeypatch.setattr("routes.wildfire.fetch_imagery_patch", fake_fetch)
    response = asyncio.run(_request("GET", "/api/wildfire/satellite?lat=31.418&lon=73.079&patch_km=2.5"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    assert body["image"]["filename"] == "satellite_31.4180_73.0790_z14.png"
    assert body["image"]["width"] == 256
    assert body["image"]["data_url"].startswith("data:image/png;base64,")
    assert base64.b64decode(body["image"]["data_url"].split(",", 1)[1]) == png
    assert body["imagery"]["source"] == "esri_world_imagery"
    assert body["location"]["latitude"] == pytest.approx(31.418)
    assert body["location"]["zoom"] == 14
    assert body["location"]["bbox"]["north"] == 31.43
    assert "Esri" in body["disclaimer"]


def test_api_satellite_errors(monkeypatch):
    def bad_lat(lat, lon, patch_km=2.5, zoom=None, timeout=15.0):
        raise ValueError("Latitude must be between -85.05 and 85.05.")

    monkeypatch.setattr("routes.wildfire.fetch_imagery_patch", bad_lat)
    response = asyncio.run(_request("GET", "/api/wildfire/satellite?lat=95&lon=73"))
    assert response.status_code == 422
    assert "Latitude" in response.json()["detail"]

    def upstream_down(lat, lon, patch_km=2.5, zoom=None, timeout=15.0):
        raise sat.SatelliteUpstreamError("tile server down")

    monkeypatch.setattr("routes.wildfire.fetch_imagery_patch", upstream_down)
    response = asyncio.run(_request("GET", "/api/wildfire/satellite?lat=31&lon=73"))
    assert response.status_code == 502
    assert "tile server down" in response.json()["detail"]

    response = asyncio.run(_request("GET", "/api/wildfire/satellite?lat=abc&lon=73"))
    assert response.status_code == 422


def test_ensure_pakistan_coordinates():
    assert sat.ensure_pakistan_coordinates(31.418, 73.079) == (31.418, 73.079)
    with pytest.raises(ValueError, match="Pakistan-only"):
        sat.ensure_pakistan_coordinates(48.8566, 2.3522)  # Paris


def test_api_satellite_rejects_outside_pakistan(monkeypatch):
    def should_not_run(*args, **kwargs):
        raise AssertionError("imagery must not be fetched outside Pakistan")

    monkeypatch.setattr("routes.wildfire.fetch_imagery_patch", should_not_run)
    response = asyncio.run(_request("GET", "/api/wildfire/satellite?lat=48.8566&lon=2.3522&patch_km=2.5"))
    assert response.status_code == 422
    assert "Pakistan-only" in response.json()["detail"]


def test_api_predict_rejects_coordinates_outside_pakistan():
    files = {"file": ("patch.png", _make_png(), "image/png")}
    outside = asyncio.run(
        _request(
            "POST",
            "/api/wildfire/predict",
            files=files,
            data={"latitude": "48.8566", "longitude": "2.3522"},
        )
    )
    assert outside.status_code == 422
    assert "Pakistan-only" in outside.json()["detail"]

    partial = asyncio.run(
        _request("POST", "/api/wildfire/predict", files=files, data={"latitude": "31.418"})
    )
    assert partial.status_code == 422
    assert "both latitude and longitude" in partial.json()["detail"]


def test_api_geocode(monkeypatch):
    monkeypatch.setattr(
        "routes.wildfire.geocode_place",
        lambda q: [{"name": "Lahore, Punjab, Pakistan", "short_name": "Lahore", "latitude": 31.565682, "longitude": 74.314183, "type": "city", "category": "place"}],
    )
    response = asyncio.run(_request("GET", "/api/wildfire/geocode?q=Lahore"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 1
    assert body["results"][0]["short_name"] == "Lahore"


def test_api_geocode_errors(monkeypatch):
    response = asyncio.run(_request("GET", "/api/wildfire/geocode?q=x"))
    assert response.status_code == 422

    def upstream_error(q):
        raise sat.SatelliteUpstreamError("nominatim down")

    monkeypatch.setattr("routes.wildfire.geocode_place", upstream_error)
    response = asyncio.run(_request("GET", "/api/wildfire/geocode?q=Lahore"))
    assert response.status_code == 502


def test_api_events(monkeypatch):
    payload = {
        "count": 1,
        "events": [{"id": "EONET_1", "title": "Test Fire", "date": "2026-12-15T00:00:00Z", "latitude": 29.6, "longitude": -93.9}],
        "source": "NASA EONET (v3)",
        "attribution": "NASA EONET",
        "days": 60,
        "fetched_at": "2026-12-21T00:00:00+00:00",
    }
    monkeypatch.setattr("routes.wildfire.fetch_active_fire_events", lambda limit=20, days=60: payload)
    response = asyncio.run(_request("GET", "/api/wildfire/events?limit=5&days=30"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    assert body["count"] == 1
    assert body["events"][0]["title"] == "Test Fire"
    assert body["events"][0]["latitude"] == 29.6


def test_api_events_upstream_error(monkeypatch):
    def upstream_error(limit=20, days=60):
        raise sat.SatelliteUpstreamError("eonet down")

    monkeypatch.setattr("routes.wildfire.fetch_active_fire_events", upstream_error)
    response = asyncio.run(_request("GET", "/api/wildfire/events"))
    assert response.status_code == 502

    response = asyncio.run(_request("GET", "/api/wildfire/events?limit=999"))
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# /predict with satellite context + history persistence
# ---------------------------------------------------------------------------


def test_api_predict_with_satellite_context():
    files = {"file": ("satellite_31.4180_73.0790_z14.png", _make_png((180, 120, 55)), "image/png")}
    data = {
        "latitude": "31.418",
        "longitude": "73.079",
        "source": "esri_world_imagery",
        "source_label": "Esri World Imagery",
        "patch_km": "2.5",
        "zoom": "14",
        "attribution": "Tiles © Esri",
        "imagery_date": "2026-12-20",
    }
    response = asyncio.run(_request("POST", "/api/wildfire/predict", files=files, data=data))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    satellite = body["input"]["satellite"]
    assert satellite["latitude"] == pytest.approx(31.418)
    assert satellite["longitude"] == pytest.approx(73.079)
    assert satellite["source"] == "esri_world_imagery"
    assert satellite["source_label"] == "Esri World Imagery"
    assert satellite["patch_km"] == 2.5
    assert satellite["zoom"] == 14.0
    assert satellite["imagery_date"] == "2026-12-20"
    assert 0.0 <= body["prediction"]["post_fire_probability"] <= 1.0


def test_api_predict_without_context_has_no_satellite_field():
    files = {"file": ("patch.png", _make_png(), "image/png")}
    response = asyncio.run(_request("POST", "/api/wildfire/predict", files=files))
    assert response.status_code == 200
    assert "satellite" not in response.json()["input"]


def test_history_persists_satellite_metadata(tmp_path, monkeypatch):
    from database import db_wildfire as dbw

    monkeypatch.setenv("WILDFIRE_STORE_PREDICTIONS", "true")
    monkeypatch.setenv("WILDFIRE_SQLITE_PATH", str(tmp_path / "sat_history.db"))

    @contextmanager
    def local_only():
        with dbw._local_connection() as conn:
            yield conn, True

    monkeypatch.setattr(dbw, "_connection", local_only)

    result = {
        "model": {"version": "1.0.0"},
        "prediction": {
            "post_fire_probability": 0.42,
            "burn_scar_detected": False,
            "label": "pre_fire",
            "risk_level": "moderate",
            "confidence": 0.58,
            "threshold_used": 0.5,
        },
        "input": {
            "filename": "satellite_31.4180_73.0790_z14.png",
            "content_type": "image/png",
            "width": 256,
            "height": 256,
            "resized_to": [96, 96],
            "satellite": {
                "latitude": 31.418,
                "longitude": 73.079,
                "source": "esri_world_imagery",
                "source_label": "Esri World Imagery",
                "patch_km": 2.5,
                "zoom": 14,
            },
        },
    }
    assert dbw.save_wildfire_prediction(result, filename="satellite_31.4180_73.0790_z14.png") is True
    records = dbw.list_wildfire_predictions(limit=5)
    assert len(records) == 1
    satellite = records[0]["satellite"]
    assert satellite["latitude"] == pytest.approx(31.418)
    assert satellite["longitude"] == pytest.approx(73.079)
    assert satellite["source_label"] == "Esri World Imagery"
