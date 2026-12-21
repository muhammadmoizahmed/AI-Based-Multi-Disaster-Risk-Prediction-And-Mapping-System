"""Flood LSTM API routes."""

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from typing import List, Optional

from services.flood_lstm_service import (
    get_city_history,
    list_cities,
    model_info,
    overview,
    predict_by_city_auto,
    predict_sequence,
    predict_what_if,
)
from utils.dependencies import get_optional_user

router = APIRouter(prefix="/api/flood-lstm", tags=["Flood LSTM"])


class SequenceRequest(BaseModel):
    sequence: List[List[float]] = Field(
        ...,
        description="14 chronological observations, each with 7 numeric features in the trained order.",
    )


class FloodWhatIfRequest(BaseModel):
    rainfall_mm: float = Field(..., ge=0, le=100000)
    river_level_m: float = Field(..., ge=0, le=100000)
    month: Optional[int] = Field(None, ge=1, le=12)


@router.get("/model-info")
async def get_info():
    try:
        return model_info()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/cities")
async def get_cities():
    try:
        return list_cities()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/history")
async def get_history(city: str = Query(..., min_length=1), limit: int = Query(10, ge=1, le=100)):
    try:
        return get_city_history(city, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/overview")
async def get_overview(
    limit: int = Query(50, ge=1, le=200),
    live: bool = Query(False),
):
    try:
        return await run_in_threadpool(overview, limit, live)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/what-if")
async def predict_flood_what_if(req: FloodWhatIfRequest):
    """Weather-only flood simulation from user-entered rain and river level."""
    try:
        return await run_in_threadpool(
            predict_what_if, req.rainfall_mm, req.river_level_m, req.month
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/predict")
async def predict(
    req: SequenceRequest,
    current_user: dict = Depends(get_optional_user),
):
    try:
        return await run_in_threadpool(
            predict_sequence,
            req.sequence,
            current_user["id"] if current_user else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/predict-by-city")
async def predict_by_city_endpoint(
    city: str = Query(..., min_length=1),
    live: bool = Query(False),
    current_user: dict = Depends(get_optional_user),
):
    try:
        return await run_in_threadpool(
            predict_by_city_auto,
            city,
            live,
            current_user["id"] if current_user else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
