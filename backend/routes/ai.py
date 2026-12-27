"""
AI chat route for disaster management assistance.

Conversations are persisted per signed-in user (and per browser ``session_id``
for guests) so the assistant remembers earlier turns across pages, sessions and
devices. When the caller does not provide a city, the user's saved location or
an IP-based guess is used instead of a hard-coded default.
"""
import re
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool

from database.db_chat import (
    add_chat_message,
    clear_chat_history as delete_chat_history,
    get_chat_history as load_chat_history,
)
from models.auth_models import ChatRequest
from services.chat_nlp import find_city
from services.gemini_service import get_ai_response
from services.weather_service import get_client_ip, get_location_from_ip
from utils.dependencies import get_optional_user


router = APIRouter(prefix="/api/ai", tags=["AI"])

MAX_MESSAGE_LENGTH = 4000
MAX_HISTORY_TURNS = 40


def _clean_session_id(session_id: Optional[str]) -> Optional[str]:
    if not session_id:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9_\-.:]", "", str(session_id).strip())[:128]
    return cleaned or None


def _usable_city(value) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if find_city(text):
        return text
    first = text.split(",")[0].strip()
    if first and first != text and find_city(first):
        return first
    return None


def _resolve_city(request_city, user, ip_address) -> Optional[str]:
    city = _usable_city(request_city)
    if city:
        return city
    if isinstance(user, dict):
        city = _usable_city(user.get("location") or user.get("city"))
        if city:
            return city
    try:
        location = get_location_from_ip(ip_address)
    except Exception:
        location = None
    if isinstance(location, dict) and "error" not in location:
        city = _usable_city(location.get("city"))
        if city:
            return city
    return None


def _clean_history(history, current_message: str) -> List[dict]:
    cleaned = []
    for item in history or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or item.get("type") or "").strip().lower()
        content = str(item.get("content") or item.get("message") or "").strip()
        if not content:
            continue
        if role == "user":
            normalized_role = "user"
        elif role in ("bot", "assistant", "model"):
            normalized_role = "bot"
        else:
            continue
        cleaned.append({"role": normalized_role, "content": content[:MAX_MESSAGE_LENGTH]})
    # The frontend sends history after appending the current message; drop that
    # trailing duplicate so it is not counted twice.
    if (
        cleaned
        and cleaned[-1]["role"] == "user"
        and cleaned[-1]["content"].strip() == (current_message or "").strip()
    ):
        cleaned.pop()
    return cleaned[-MAX_HISTORY_TURNS:]


def _load_history(user_id, session_id, request_history, current_message: str) -> List[dict]:
    stored = load_chat_history(user_id, session_id, limit=MAX_HISTORY_TURNS)
    stored_turns = [
        {"role": message.get("role") or "bot", "content": message.get("content") or ""}
        for message in stored
        if message.get("content")
    ]
    client_turns = _clean_history(request_history, current_message)
    if stored_turns and len(stored_turns) >= len(client_turns):
        return stored_turns
    if client_turns:
        return client_turns
    return stored_turns


def _process_chat(
    message: str,
    request_history,
    request_city,
    session_id: Optional[str],
    user: Optional[dict],
    ip_address: Optional[str],
) -> dict:
    user_id = user.get("id") if isinstance(user, dict) else None
    user_name = (user.get("name") if isinstance(user, dict) else None) or None
    city = _resolve_city(request_city, user, ip_address)
    history = _load_history(user_id, session_id, request_history, message)

    should_persist = user_id is not None or bool(session_id)
    if should_persist:
        add_chat_message(user_id, session_id, "user", message, city)

    result = get_ai_response(message, history, city, user_name)
    if not isinstance(result, dict):
        result = {"response": str(result)}

    response_text = result.get("response")
    if should_persist and response_text:
        add_chat_message(user_id, session_id, "bot", str(response_text), city)
    if city:
        result["city"] = city
    return result


@router.post("/chat")
async def ai_chat(
    request: ChatRequest,
    http_request: Request,
    user: Optional[dict] = Depends(get_optional_user),
):
    message = (request.message or "").strip()[:MAX_MESSAGE_LENGTH]
    if not message:
        return {"response": "Please type a message so I can help.", "error": "empty_message"}
    session_id = _clean_session_id(request.session_id)
    ip_address = get_client_ip(http_request)
    return await run_in_threadpool(
        _process_chat,
        message,
        request.history,
        request.city,
        session_id,
        user,
        ip_address,
    )


@router.get("/chat/history")
async def ai_chat_history(
    session_id: Optional[str] = Query(default=None),
    limit: int = Query(default=MAX_HISTORY_TURNS, ge=1, le=100),
    user: Optional[dict] = Depends(get_optional_user),
):
    user_id = user.get("id") if isinstance(user, dict) else None
    cleaned_session = _clean_session_id(session_id)
    if user_id is None and not cleaned_session:
        return {"messages": [], "authenticated": bool(user)}
    messages = await run_in_threadpool(load_chat_history, user_id, cleaned_session, limit)
    return {"messages": messages, "authenticated": bool(user)}


@router.delete("/chat/history")
async def ai_chat_history_delete(
    session_id: Optional[str] = Query(default=None),
    user: Optional[dict] = Depends(get_optional_user),
):
    user_id = user.get("id") if isinstance(user, dict) else None
    cleaned_session = _clean_session_id(session_id)
    cleared = await run_in_threadpool(delete_chat_history, user_id, cleaned_session)
    return {"success": bool(cleared)}
