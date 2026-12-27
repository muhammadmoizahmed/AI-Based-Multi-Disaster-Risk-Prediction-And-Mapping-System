"""Database helpers for per-user AI chat memory.

Signed-in users have their conversation persisted against ``user_id`` so the
assistant remembers previous turns across pages, sessions and devices. Guests
are scoped by a browser-generated ``session_id`` instead.
"""

from __future__ import annotations

import logging
from typing import Optional

from database.db_config import get_db_connection, USE_SQLITE

logger = logging.getLogger("disasterguard.database")

_MAX_CONTENT_LENGTH = 8000


def _ph(value=None) -> str:
    return "?" if USE_SQLITE else "%s"


def _normalize_owner(user_id: Optional[int], session_id: Optional[str]):
    try:
        user_id = int(user_id) if user_id is not None else None
    except (TypeError, ValueError):
        user_id = None
    session_id = (str(session_id).strip()[:128] or None) if session_id else None
    return user_id, session_id


def add_chat_message(
    user_id: Optional[int],
    session_id: Optional[str],
    role: str,
    content: str,
    city: Optional[str] = None,
) -> bool:
    """Persist a single chat turn for a user or guest session."""
    user_id, session_id = _normalize_owner(user_id, session_id)
    role = (role or "").strip().lower()
    if role not in ("user", "bot"):
        return False
    content = (content or "").strip()[:_MAX_CONTENT_LENGTH]
    if not content or (user_id is None and not session_id):
        return False
    city = (str(city).strip()[:128] or None) if city else None

    conn = None
    cursor = None
    try:
        with get_db_connection() as conn:
            if not conn:
                return False
            cursor = conn.cursor()
            p = _ph()
            if user_id is not None:
                cursor.execute(
                    f"""INSERT INTO chat_messages (user_id, session_id, role, content, city)
                        VALUES ({p}, {p}, {p}, {p}, {p})""",
                    (user_id, session_id, role, content, city),
                )
            else:
                cursor.execute(
                    f"""INSERT INTO chat_messages (user_id, session_id, role, content, city)
                        VALUES (NULL, {p}, {p}, {p}, {p})""",
                    (session_id, role, content, city),
                )
            conn.commit()
            return True
    except Exception:
        logger.exception("Failed to save chat message")
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        return False
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass


def get_chat_history(
    user_id: Optional[int] = None,
    session_id: Optional[str] = None,
    limit: int = 40,
) -> list:
    """Return the most recent chat turns for an owner, oldest first."""
    user_id, session_id = _normalize_owner(user_id, session_id)
    if user_id is None and not session_id:
        return []
    try:
        limit = max(1, min(int(limit or 40), 200))
    except (TypeError, ValueError):
        limit = 40

    conn = None
    cursor = None
    try:
        with get_db_connection() as conn:
            if not conn:
                return []
            cursor = conn.cursor()
            p = _ph()
            if user_id is not None:
                where = f"user_id = {p}"
                params = (user_id, limit)
            else:
                where = f"user_id IS NULL AND session_id = {p}"
                params = (session_id, limit)
            cursor.execute(
                f"""SELECT role, content, city, created_at
                    FROM chat_messages
                    WHERE {where}
                    ORDER BY id DESC
                    LIMIT {p}""",
                params,
            )
            rows = cursor.fetchall()
            messages = [dict(row) for row in rows]
            messages.reverse()
            history = []
            for row in messages:
                created_at = row.get("created_at")
                if hasattr(created_at, "isoformat"):
                    created_at = created_at.isoformat()
                history.append({
                    "role": row.get("role") or "bot",
                    "content": row.get("content") or "",
                    "city": row.get("city"),
                    "created_at": created_at,
                })
            return history
    except Exception:
        logger.exception("Failed to load chat history")
        return []
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass


def clear_chat_history(
    user_id: Optional[int] = None,
    session_id: Optional[str] = None,
) -> bool:
    """Delete every stored chat turn for an owner."""
    user_id, session_id = _normalize_owner(user_id, session_id)
    if user_id is None and not session_id:
        return False

    conn = None
    cursor = None
    try:
        with get_db_connection() as conn:
            if not conn:
                return False
            cursor = conn.cursor()
            p = _ph()
            if user_id is not None:
                where = f"user_id = {p}"
                params = (user_id,)
            else:
                where = f"user_id IS NULL AND session_id = {p}"
                params = (session_id,)
            cursor.execute(f"DELETE FROM chat_messages WHERE {where}", params)
            conn.commit()
            return True
    except Exception:
        logger.exception("Failed to clear chat history")
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        return False
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass
