"""Live satellite imagery helpers for the Wildfire CNN.

Provides upstreams used by the Wildfire page:

- **Esri World Imagery** XYZ tiles: stitched server-side into a 256x256
  high-resolution true-colour satellite patch centred on a lat/lon for any
  point on Earth. This is the image fed to the CNN.
- **OpenStreetMap Nominatim**: place-name search (restricted to Pakistan) so
  a user can search a Pakistani city instead of clicking the map.
- **NASA FIRMS**: live active fire hotspots for Pakistan (requires FIRMS MAP_KEY).
- **NASA EONET (v3)**: recently detected wildfire events, filtered to the
  Pakistan bounding box, used as fallback when FIRMS is unavailable.

The module only downloads, stitches and caches; inference lives in
``services.wildfire_service``.
"""

from __future__ import annotations

import io
import json
import logging
import math
import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Optional

import csv

import requests
from PIL import Image, UnidentifiedImageError

logger = logging.getLogger("disasterguard.wildfire.satellite")

TILE_SIZE = 256
DEFAULT_PATCH_SIZE = 256
DEFAULT_PATCH_KM = 2.5
MIN_PATCH_KM = 0.5
MAX_PATCH_KM = 20.0
MIN_ZOOM = 8
MAX_ZOOM = 18
MAX_MERCATOR_LAT = 85.05112878
EQUATOR_METERS_PER_PIXEL_Z0 = 156543.03392

ESRI_TILE_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery"
    "/MapServer/tile/{z}/{y}/{x}"
)
ESRI_SOURCE = "esri_world_imagery"
ESRI_SOURCE_LABEL = "Esri World Imagery"
ESRI_ATTRIBUTION = (
    "Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics, "
    "and the GIS User Community"
)

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
EONET_EVENTS_URL = "https://eonet.gsfc.nasa.gov/api/v3/events"
UPSTREAM_USER_AGENT = "DisasterGuard-Wildfire/1.0 (satellite imagery feature)"
# The Wildfire page is Pakistan-only: place search and fire reports are limited
# to this bounding box.
PAKISTAN_BBOX = {"min_lat": 23.5, "max_lat": 37.5, "min_lon": 60.5, "max_lon": 78.5}

FIRMS_API_URL = "https://firms.modaps.eosdis.nasa.gov/api/area/csv/{map_key}/{source}/{area}/{day_range}"
FIRMS_SOURCE = os.getenv("FIRMS_SOURCE", "VIIRS_SNPP_NRT")
FIRMS_DEFAULT_DAYS = int(os.getenv("FIRMS_DAYS", "2"))
FIRMS_FALLBACK_SOURCES = [
    FIRMS_SOURCE,
    "VIIRS_NOAA20_NRT",
    "VIIRS_SNPP_SP",
    "VIIRS_NOAA20_SP",
    "MODIS_NRT",
]

TILE_CACHE_MAX = 512
GEOCODE_CACHE_MAX = 256
EVENTS_CACHE_TTL_SECONDS = 300

_tile_cache: "OrderedDict[tuple[int, int, int], Image.Image]" = OrderedDict()
_tile_cache_lock = threading.Lock()
_geocode_cache: "OrderedDict[str, list[dict]]" = OrderedDict()
_geocode_cache_lock = threading.Lock()
_events_cache: dict = {"key": None, "expires": 0.0, "payload": None}
_events_cache_lock = threading.Lock()
_thread_local = threading.local()


class SatelliteUpstreamError(RuntimeError):
    """Raised when a satellite/geocoding/events upstream is unreachable."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _session() -> requests.Session:
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = requests.Session()
        session.headers.update({"User-Agent": UPSTREAM_USER_AGENT})
        _thread_local.session = session
    return session


# ---------------------------------------------------------------------------
# Tile math
# ---------------------------------------------------------------------------


def _validate_coordinates(lat: float, lon: float) -> tuple[float, float]:
    lat = float(lat)
    lon = float(lon)
    if not math.isfinite(lat) or not math.isfinite(lon):
        raise ValueError("Latitude and longitude must be finite numbers.")
    if lat < -MAX_MERCATOR_LAT or lat > MAX_MERCATOR_LAT:
        raise ValueError(
            f"Latitude must be between -{MAX_MERCATOR_LAT:.2f} and {MAX_MERCATOR_LAT:.2f}."
        )
    if lon < -180.0 or lon > 180.0:
        raise ValueError("Longitude must be between -180 and 180.")
    return lat, lon


def ensure_pakistan_coordinates(lat: float, lon: float) -> tuple[float, float]:
    """Validate coordinates and require them to fall inside the Pakistan bounding box."""
    lat, lon = _validate_coordinates(lat, lon)
    bbox = PAKISTAN_BBOX
    if not (
        bbox["min_lat"] <= lat <= bbox["max_lat"]
        and bbox["min_lon"] <= lon <= bbox["max_lon"]
    ):
        raise ValueError(
            "Wildfire monitoring is Pakistan-only: latitude must be "
            f"{bbox['min_lat']}-{bbox['max_lat']} and longitude "
            f"{bbox['min_lon']}-{bbox['max_lon']}."
        )
    return lat, lon


def zoom_for_patch(lat: float, patch_km: float, size: int = DEFAULT_PATCH_SIZE) -> int:
    """Choose the XYZ zoom whose ground resolution best matches ``patch_km``."""
    meters_per_pixel = (patch_km * 1000.0) / size
    zoom = math.log2(
        EQUATOR_METERS_PER_PIXEL_Z0 * math.cos(math.radians(lat)) / meters_per_pixel
    )
    return max(MIN_ZOOM, min(MAX_ZOOM, int(round(zoom))))


def ground_resolution_m(lat: float, zoom: int) -> float:
    return EQUATOR_METERS_PER_PIXEL_Z0 * math.cos(math.radians(lat)) / (2**zoom)


def lonlat_to_world_px(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    world = (2**zoom) * TILE_SIZE
    px = (lon + 180.0) / 360.0 * world
    sin_lat = math.sin(math.radians(lat))
    py = (0.5 - math.log((1.0 + sin_lat) / (1.0 - sin_lat)) / (4.0 * math.pi)) * world
    return px, py


def world_px_to_lonlat(px: float, py: float, zoom: int) -> tuple[float, float]:
    world = (2**zoom) * TILE_SIZE
    lon = px / world * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * py / world))))
    return lat, lon


def tile_layout(lat: float, lon: float, zoom: int, size: int = DEFAULT_PATCH_SIZE) -> dict:
    """Return the tile window and crop needed for a centred ``size`` patch."""
    px, py = lonlat_to_world_px(lat, lon, zoom)
    left = int(round(px - size / 2.0))
    top = int(round(py - size / 2.0))
    x0 = left // TILE_SIZE
    y0 = top // TILE_SIZE
    x1 = (left + size - 1) // TILE_SIZE
    y1 = (top + size - 1) // TILE_SIZE
    north, west = world_px_to_lonlat(left, top, zoom)
    south, east = world_px_to_lonlat(left + size, top + size, zoom)
    return {
        "zoom": zoom,
        "tile_columns": list(range(x0, x1 + 1)),
        "tile_rows": list(range(y0, y1 + 1)),
        "crop_x": left - x0 * TILE_SIZE,
        "crop_y": top - y0 * TILE_SIZE,
        "size": size,
        "bbox": {
            "north": round(north, 6),
            "south": round(south, 6),
            "west": round(west, 6),
            "east": round(east, 6),
        },
    }


# ---------------------------------------------------------------------------
# Esri World Imagery tiles
# ---------------------------------------------------------------------------


def _fetch_tile(zoom: int, x: int, y: int, timeout: float = 15.0) -> Image.Image:
    """Download (or return from cache) one 256x256 satellite tile."""
    key = (zoom, x, y)
    with _tile_cache_lock:
        cached = _tile_cache.get(key)
        if cached is not None:
            _tile_cache.move_to_end(key)
            return cached

    url = ESRI_TILE_URL.format(z=zoom, x=x, y=y)
    try:
        response = _session().get(url, timeout=(5.0, timeout))
        response.raise_for_status()
        content_type = (response.headers.get("Content-Type") or "").lower()
        if content_type and not content_type.startswith("image/"):
            raise SatelliteUpstreamError(
                f"Satellite tile server returned {content_type!r} for tile {zoom}/{y}/{x}."
            )
        with Image.open(io.BytesIO(response.content)) as raw:
            raw.load()
            image = raw.convert("RGB")
    except SatelliteUpstreamError:
        raise
    except (requests.RequestException, UnidentifiedImageError, OSError, ValueError) as exc:
        raise SatelliteUpstreamError(
            f"Could not download satellite tile (z={zoom}, x={x}, y={y}): {exc}"
        ) from exc

    with _tile_cache_lock:
        _tile_cache[key] = image
        _tile_cache.move_to_end(key)
        while len(_tile_cache) > TILE_CACHE_MAX:
            _tile_cache.popitem(last=False)
    return image


def _clamp_tile_y(y: int, zoom: int) -> int:
    limit = (2**zoom) - 1
    return max(0, min(limit, y))


def fetch_imagery_patch(
    lat: float,
    lon: float,
    patch_km: float = DEFAULT_PATCH_KM,
    zoom: Optional[int] = None,
    size: int = DEFAULT_PATCH_SIZE,
    timeout: float = 15.0,
) -> dict:
    """Fetch and stitch a ``size`` x ``size`` satellite patch around ``lat/lon``.

    Returns ``{"image_bytes": <PNG bytes>, "metadata": {...}}``.
    """
    lat, lon = _validate_coordinates(lat, lon)
    try:
        patch_km = float(patch_km)
    except (TypeError, ValueError) as exc:
        raise ValueError("patch_km must be a number of kilometres.") from exc
    if not math.isfinite(patch_km) or patch_km < MIN_PATCH_KM or patch_km > MAX_PATCH_KM:
        raise ValueError(
            f"patch_km must be between {MIN_PATCH_KM} and {MAX_PATCH_KM} km."
        )
    size = int(size)
    if size != DEFAULT_PATCH_SIZE:
        raise ValueError(f"Only {DEFAULT_PATCH_SIZE}px satellite patches are supported.")

    if zoom is None:
        zoom = zoom_for_patch(lat, patch_km, size)
    else:
        zoom = int(zoom)
        if zoom < MIN_ZOOM or zoom > MAX_ZOOM:
            raise ValueError(f"zoom must be between {MIN_ZOOM} and {MAX_ZOOM}.")

    layout = tile_layout(lat, lon, zoom, size)
    columns = layout["tile_columns"]
    rows = layout["tile_rows"]
    tiles_in_world = 2**zoom

    requested_tiles = []
    for tile_y in rows:
        for tile_x in columns:
            wrapped_x = tile_x % tiles_in_world
            safe_y = _clamp_tile_y(tile_y, zoom)
            requested_tiles.append((zoom, wrapped_x, safe_y, tile_x, tile_y))

    tiles: dict[tuple[int, int], Image.Image] = {}
    try:
        with ThreadPoolExecutor(max_workers=min(4, len(requested_tiles))) as pool:
            futures = {
                pool.submit(_fetch_tile, z, wx, sy, timeout): (tx, ty)
                for (z, wx, sy, tx, ty) in requested_tiles
            }
            for future, (tx, ty) in futures.items():
                tiles[(tx, ty)] = future.result()
    except SatelliteUpstreamError:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        raise SatelliteUpstreamError(f"Could not stitch satellite tiles: {exc}") from exc

    canvas = Image.new(
        "RGB",
        (len(columns) * TILE_SIZE, len(rows) * TILE_SIZE),
    )
    for tile_y in rows:
        for tile_x in columns:
            tile = tiles[(tile_x, tile_y)]
            canvas.paste(
                tile,
                ((tile_x - columns[0]) * TILE_SIZE, (tile_y - rows[0]) * TILE_SIZE),
            )

    ox, oy = layout["crop_x"], layout["crop_y"]
    patch = canvas.crop((ox, oy, ox + size, oy + size))
    buffer = io.BytesIO()
    patch.save(buffer, format="PNG")

    resolution = ground_resolution_m(lat, zoom)
    filename = f"satellite_{lat:.4f}_{lon:.4f}_z{zoom}.png"
    metadata = {
        "filename": filename,
        "source": ESRI_SOURCE,
        "source_label": ESRI_SOURCE_LABEL,
        "attribution": ESRI_ATTRIBUTION,
        "latitude": round(lat, 6),
        "longitude": round(lon, 6),
        "zoom": zoom,
        "patch_km": round(patch_km, 3),
        "actual_patch_km": round(resolution * size / 1000.0, 3),
        "ground_resolution_m": round(resolution, 2),
        "patch_width_px": size,
        "patch_height_px": size,
        "bbox": layout["bbox"],
        "tiles_fetched": len(requested_tiles),
        "fetched_at": _utc_now(),
    }
    return {"image_bytes": buffer.getvalue(), "metadata": metadata}


# ---------------------------------------------------------------------------
# Place search (OpenStreetMap Nominatim)
# ---------------------------------------------------------------------------


def geocode_place(query: str, limit: int = 5, timeout: float = 12.0) -> list[dict]:
    """Look up a place name and return candidate lat/lon results."""
    query = " ".join((query or "").split())
    if len(query) < 2:
        raise ValueError("Search text must be at least 2 characters.")
    if len(query) > 120:
        raise ValueError("Search text is too long (maximum 120 characters).")
    limit = max(1, min(int(limit), 5))

    cache_key = f"{query.lower()}|{limit}"
    with _geocode_cache_lock:
        cached = _geocode_cache.get(cache_key)
        if cached is not None:
            _geocode_cache.move_to_end(cache_key)
            return cached

    try:
        response = _session().get(
            NOMINATIM_URL,
            params={
                "q": query,
                "format": "jsonv2",
                "limit": limit,
                "addressdetails": 0,
                "accept-language": "en",
                "countrycodes": "pk",
            },
            timeout=(5.0, timeout),
        )
        response.raise_for_status()
        raw_results = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise SatelliteUpstreamError(f"Place search failed: {exc}") from exc

    results = []
    for item in raw_results if isinstance(raw_results, list) else []:
        try:
            latitude = float(item.get("lat"))
            longitude = float(item.get("lon"))
        except (TypeError, ValueError):
            continue
        name = str(item.get("display_name") or item.get("name") or query)
        results.append(
            {
                "name": name,
                "short_name": name.split(",")[0].strip(),
                "latitude": round(latitude, 6),
                "longitude": round(longitude, 6),
                "type": item.get("type"),
                "category": item.get("category"),
            }
        )

    with _geocode_cache_lock:
        _geocode_cache[cache_key] = results
        _geocode_cache.move_to_end(cache_key)
        while len(_geocode_cache) > GEOCODE_CACHE_MAX:
            _geocode_cache.popitem(last=False)
    return results


# ---------------------------------------------------------------------------
# Live wildfire events (NASA EONET v3)
# ---------------------------------------------------------------------------


def _first_lon_lat(coords) -> Optional[tuple[float, float]]:
    """Extract the first ``(lon, lat)`` pair from EONET geometry coordinates."""
    if not isinstance(coords, (list, tuple)) or not coords:
        return None
    if len(coords) >= 2 and all(isinstance(value, (int, float)) for value in coords[:2]):
        return float(coords[0]), float(coords[1])
    for child in coords:
        pair = _first_lon_lat(child)
        if pair is not None:
            return pair
    return None


def _within_bbox(lat: float, lon: float, bbox: Optional[dict]) -> bool:
    if not bbox:
        return True
    return (
        bbox["min_lat"] <= lat <= bbox["max_lat"]
        and bbox["min_lon"] <= lon <= bbox["max_lon"]
    )


def _firms_map_key() -> str:
    return (
        os.getenv("FIRMS_MAP_KEY", "").strip()
        or os.getenv("firms_map_key", "").strip()
    )


def _firms_area() -> str:
    bbox = PAKISTAN_BBOX
    # FIRMS area format: west,south,east,north
    return f"{bbox['min_lon']},{bbox['min_lat']},{bbox['max_lon']},{bbox['max_lat']}"


def _parse_firms_rows(rows: list[dict], bbox: Optional[dict] = None) -> list[dict]:
    events = []
    for row in rows:
        try:
            lat = float(row.get("latitude"))
            lon = float(row.get("longitude"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(lat) and math.isfinite(lon)):
            continue
        if not (-MAX_MERCATOR_LAT <= lat <= MAX_MERCATOR_LAT and -180 <= lon <= 180):
            continue
        if not _within_bbox(lat, lon, bbox):
            continue

        date = str(row.get("acq_date") or "").strip()
        acq_time = str(row.get("acq_time") or "").strip().zfill(4)
        timestamp = None
        if date:
            timestamp = f"{date}T{acq_time[:2]}:{acq_time[2:4]}:00Z" if len(acq_time) == 4 else f"{date}T00:00:00Z"

        confidence = str(row.get("confidence") or "").strip()
        frp = row.get("frp")
        brightness = row.get("bright_ti4") or row.get("brightness")
        magnitude = None
        try:
            if frp not in (None, ""):
                magnitude = {"value": round(float(frp), 2), "unit": "MW"}
            elif brightness not in (None, ""):
                magnitude = {"value": round(float(brightness), 2), "unit": "K"}
        except (TypeError, ValueError):
            magnitude = None

        source = str(row.get("instrument") or row.get("satellite") or "FIRMS").strip()
        satellite = str(row.get("satellite") or "").strip()
        daynight = str(row.get("daynight") or "").strip().upper()
        dn_label = "Day" if daynight == "D" else "Night" if daynight == "N" else ""
        title_bits = ["Active fire hotspot"]
        if satellite:
            title_bits.append(satellite)
        if confidence:
            title_bits.append(f"confidence {confidence}")
        title = " - ".join(title_bits)

        event_id = f"firms:{lat:.4f}:{lon:.4f}:{date}:{acq_time}:{source}"
        events.append(
            {
                "id": event_id,
                "title": title,
                "date": timestamp,
                "latitude": round(lat, 6),
                "longitude": round(lon, 6),
                "magnitude": magnitude,
                "category": "Active Hotspot",
                "source": f"NASA FIRMS ({source})",
                "source_url": "https://firms.modaps.eosdis.nasa.gov/",
                "link": "https://firms.modaps.eosdis.nasa.gov/map/",
                "confidence": confidence or None,
                "daynight": dn_label or None,
            }
        )

    # Deduplicate nearby same-day hits to keep map readable.
    deduped = {}
    for item in events:
        key = (
            round(item["latitude"], 3),
            round(item["longitude"], 3),
            (item.get("date") or "")[:10],
        )
        existing = deduped.get(key)
        if existing is None:
            deduped[key] = item
            continue
        # Keep higher FRP/magnitude.
        old_val = ((existing.get("magnitude") or {}).get("value") or 0)
        new_val = ((item.get("magnitude") or {}).get("value") or 0)
        if new_val > old_val:
            deduped[key] = item

    result = list(deduped.values())
    result.sort(key=lambda item: item.get("date") or "", reverse=True)
    return result


def _fetch_firms_events(limit: int = 20, days: int = 2, timeout: float = 15.0) -> Optional[dict]:
    map_key = _firms_map_key()
    if not map_key:
        return None

    area = _firms_area()
    # NASA FIRMS area API accepts day_range in [1..5] only.
    day_range = max(1, min(int(days), 5))
    errors = []
    rows = []
    used_source = FIRMS_SOURCE

    for source in FIRMS_FALLBACK_SOURCES:
        used_source = source
        url = FIRMS_API_URL.format(map_key=map_key, source=source, area=area, day_range=day_range)
        try:
            response = _session().get(url, timeout=(5.0, timeout))
            if response.status_code in (400, 401, 403, 404):
                errors.append(f"{source}: HTTP {response.status_code}")
                continue
            response.raise_for_status()
            text = (response.text or "").strip()
            if not text:
                rows = []
                break
            # FIRMS sometimes returns "Invalid MAP_KEY" / error text.
            lower = text.lower()
            if lower.startswith("invalid") or "error" in lower[:80]:
                errors.append(f"{source}: {text[:120]}")
                continue
            parsed = list(csv.DictReader(io.StringIO(text)))
            if parsed and "latitude" in (parsed[0].keys() or []):
                rows = parsed
                break
            # No-latitude payload means no rows / unexpected format.
            rows = []
            break
        except (requests.RequestException, csv.Error, ValueError) as exc:
            errors.append(f"{source}: {exc}")
            continue

    if not rows and errors and all("HTTP 4" in err or "Invalid" in err for err in errors):
        raise SatelliteUpstreamError("NASA FIRMS request failed: " + " | ".join(errors[:3]))

    events = _parse_firms_rows(rows, bbox=PAKISTAN_BBOX)
    return {
        "count": len(events[:limit]),
        "events": events[:limit],
        "country": "Pakistan",
        "bbox": dict(PAKISTAN_BBOX),
        "source": f"NASA FIRMS ({used_source})",
        "attribution": "NASA FIRMS - https://firms.modaps.eosdis.nasa.gov/",
        "days": day_range,
        "fetched_at": _utc_now(),
        "live": True,
    }


def _parse_eonet_events(payload: dict, bbox: Optional[dict] = None) -> list[dict]:
    events = []
    for event in payload.get("events") or []:
        geometries = event.get("geometry") or []
        latest = geometries[-1] if geometries else None
        if not latest:
            continue
        pair = _first_lon_lat(latest.get("coordinates"))
        if pair is None:
            continue
        lon, lat = pair
        if not (math.isfinite(lat) and math.isfinite(lon)):
            continue
        if not (-MAX_MERCATOR_LAT <= lat <= MAX_MERCATOR_LAT and -180 <= lon <= 180):
            continue
        if not _within_bbox(lat, lon, bbox):
            continue

        magnitudes = latest.get("magnitudes") or []
        magnitude = None
        for entry in magnitudes:
            if isinstance(entry, dict) and isinstance(entry.get("value"), (int, float)):
                magnitude = {
                    "value": entry.get("value"),
                    "unit": entry.get("unit"),
                }
                break

        sources = event.get("sources") or []
        source = sources[0] if sources else {}
        categories = event.get("categories") or []
        events.append(
            {
                "id": event.get("id"),
                "title": event.get("title") or "Wildfire event",
                "date": latest.get("date"),
                "latitude": round(lat, 6),
                "longitude": round(lon, 6),
                "magnitude": magnitude,
                "category": (categories[0].get("title") if categories else "Wildfires"),
                "source": source.get("id"),
                "source_url": source.get("url"),
                "link": event.get("link"),
            }
        )
    events.sort(key=lambda item: item.get("date") or "", reverse=True)
    return events


def fetch_active_fire_events(limit: int = 20, days: int = 2, timeout: float = 12.0) -> dict:
    """Return active fire hotspots for Pakistan.

    Primary source: NASA FIRMS (live hotspots, uses FIRMS_MAP_KEY).
    Fallback: NASA EONET wildfire events (public, lower coverage).
    """
    limit = max(1, min(int(limit), 50))
    # FIRMS supports up to 5 days; cap before calling so live data never 400s.
    days = max(1, min(int(days), 5))
    cache_key = f"firms:{limit}|{days}|{FIRMS_SOURCE}"
    now = time.time()
    with _events_cache_lock:
        if (
            _events_cache.get("key") == cache_key
            and _events_cache.get("expires", 0) > now
            and _events_cache.get("payload") is not None
        ):
            return json.loads(json.dumps(_events_cache["payload"]))

    result = None
    firms_error = None
    try:
        result = _fetch_firms_events(limit=limit, days=days, timeout=timeout)
    except SatelliteUpstreamError as exc:
        firms_error = str(exc)
        logger.warning("FIRMS unavailable, falling back to EONET: %s", exc)

    if result is None:
        # Fallback to EONET so page still works without a FIRMS key.
        eonet_days = max(days, 60)
        try:
            response = _session().get(
                EONET_EVENTS_URL,
                params={"category": "wildfires", "days": eonet_days, "limit": 1000},
                timeout=(5.0, timeout),
            )
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            if firms_error:
                raise SatelliteUpstreamError(firms_error) from exc
            raise SatelliteUpstreamError(f"NASA EONET request failed: {exc}") from exc

        events = _parse_eonet_events(
            payload if isinstance(payload, dict) else {},
            bbox=PAKISTAN_BBOX,
        )
        result = {
            "count": len(events[:limit]),
            "events": events[:limit],
            "country": "Pakistan",
            "bbox": dict(PAKISTAN_BBOX),
            "source": "NASA EONET (v3)",
            "attribution": "NASA EONET - https://eonet.gsfc.nasa.gov/",
            "days": eonet_days,
            "fetched_at": _utc_now(),
            "live": False,
        }
        if firms_error:
            result["warning"] = firms_error

    with _events_cache_lock:
        _events_cache.update(
            {"key": cache_key, "expires": now + EVENTS_CACHE_TTL_SECONDS, "payload": result}
        )
    return result
