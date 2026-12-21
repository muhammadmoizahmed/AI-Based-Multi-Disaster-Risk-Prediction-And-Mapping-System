"""Wildfire CNN API routes.

Endpoints under ``/api/wildfire``:

- ``GET  /model-info``   model contract, metrics and dataset summary.
- ``GET  /satellite``    fetch a live high-resolution satellite patch for lat/lon.
- ``GET  /geocode``      search a place name and return coordinates.
- ``GET  /events``       recently detected wildfire events (NASA EONET).
- ``POST /predict``      classify an uploaded/fetched image patch (pre-fire vs post-fire).
- ``GET  /predictions``  stored prediction history.
"""

import base64
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool

from services.wildfire_satellite import (
    SatelliteUpstreamError,
    ensure_pakistan_coordinates,
    fetch_active_fire_events,
    fetch_imagery_patch,
    geocode_place,
)
from services.wildfire_service import (
    MAX_UPLOAD_BYTES,
    model_info,
    predict_image,
    recent_predictions,
)

router = APIRouter(prefix="/api/wildfire", tags=["Wildfire CNN"])

_ALLOWED_CONTENT_TYPES = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
    "image/bmp",
    "image/tiff",
}


@router.get("/model-info")
async def get_model_info():
    try:
        return model_info()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/satellite")
async def get_satellite_patch(
    lat: float = Query(..., description="Latitude of the patch centre (WGS84)"),
    lon: float = Query(..., description="Longitude of the patch centre (WGS84)"),
    patch_km: float = Query(2.5, description="Patch width in kilometres (0.5-20)"),
    zoom: Optional[int] = Query(None, description="Optional XYZ zoom override (8-18)"),
):
    """Fetch a live satellite image patch (Esri World Imagery) for a location in Pakistan."""
    try:
        lat, lon = ensure_pakistan_coordinates(lat, lon)
        patch = await run_in_threadpool(
            fetch_imagery_patch, lat=lat, lon=lon, patch_km=patch_km, zoom=zoom
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SatelliteUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    image_bytes = patch["image_bytes"]
    meta = patch["metadata"]
    return {
        "success": True,
        "image": {
            "data_url": "data:image/png;base64,"
            + base64.b64encode(image_bytes).decode("ascii"),
            "filename": meta["filename"],
            "content_type": "image/png",
            "width": meta["patch_width_px"],
            "height": meta["patch_height_px"],
            "bytes": len(image_bytes),
        },
        "imagery": {
            "source": meta["source"],
            "source_label": meta["source_label"],
            "attribution": meta["attribution"],
            "fetched_at": meta["fetched_at"],
        },
        "location": {
            "latitude": meta["latitude"],
            "longitude": meta["longitude"],
            "patch_km": meta["patch_km"],
            "actual_patch_km": meta["actual_patch_km"],
            "zoom": meta["zoom"],
            "ground_resolution_m": meta["ground_resolution_m"],
            "bbox": meta["bbox"],
        },
        "disclaimer": (
            "Image is fetched live from Esri World Imagery map tiles. "
            "Imagery capture dates vary by location."
        ),
    }


@router.get("/geocode")
async def geocode(q: str = Query(..., min_length=2, max_length=120)):
    """Search a city/place name and return candidate coordinates."""
    try:
        results = await run_in_threadpool(geocode_place, q)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SatelliteUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "success": True,
        "query": q,
        "count": len(results),
        "results": results,
    }


@router.get("/events")
async def get_fire_events(
    limit: int = Query(20, ge=1, le=50),
    days: int = Query(60, ge=1, le=365),
):
    """Recently detected wildfire events from NASA EONET in Pakistan (for map markers)."""
    try:
        payload = await run_in_threadpool(fetch_active_fire_events, limit=limit, days=days)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SatelliteUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"success": True, **payload}


@router.post("/predict")
async def predict(
    file: UploadFile = File(..., description="Satellite image patch (PNG/JPEG/WebP)"),
    latitude: Optional[float] = Form(None),
    longitude: Optional[float] = Form(None),
    source: Optional[str] = Form(None),
    source_label: Optional[str] = Form(None),
    patch_km: Optional[float] = Form(None),
    zoom: Optional[int] = Form(None),
    attribution: Optional[str] = Form(None),
    imagery_date: Optional[str] = Form(None),
):
    content_type = (file.content_type or "").lower()
    if content_type and content_type not in _ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported content type {file.content_type!r}; upload a PNG, JPEG or WebP image.",
        )

    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(status_code=422, detail="Uploaded image is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Image is too large; maximum is {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
        )

    context = None
    if latitude is not None or longitude is not None:
        if latitude is None or longitude is None:
            raise HTTPException(
                status_code=422,
                detail="Provide both latitude and longitude, or neither.",
            )
        try:
            latitude, longitude = ensure_pakistan_coordinates(latitude, longitude)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        context = {
            "latitude": latitude,
            "longitude": longitude,
            "source": source,
            "source_label": source_label,
            "patch_km": patch_km,
            "zoom": zoom,
            "attribution": attribution,
            "imagery_date": imagery_date,
        }

    try:
        return await run_in_threadpool(
            predict_image, data, file.filename, file.content_type, context
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/predictions")
async def get_predictions(limit: int = Query(20, ge=1, le=100)):
    try:
        return recent_predictions(limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
