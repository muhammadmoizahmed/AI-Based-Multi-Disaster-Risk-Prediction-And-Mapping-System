"""
AI chat route for disaster management assistance
"""
from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool

from models.auth_models import ChatRequest
from services.gemini_service import get_ai_response


router = APIRouter(prefix="/api/ai", tags=["AI"])


@router.post("/chat")
async def ai_chat(request: ChatRequest):
    return await run_in_threadpool(get_ai_response, request.message, request.history, request.city)
