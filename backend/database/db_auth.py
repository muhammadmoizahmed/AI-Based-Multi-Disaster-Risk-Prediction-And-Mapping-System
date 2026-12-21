"""Database-backed storage for verification PINs and password-reset tokens.

Keeping these in the database (instead of an in-memory dict) means codes survive
server restarts and work with multiple workers — which is required for a
production deployment.
"""

from __future__ import annotations

import secrets
import string
from datetime import datetime, timedelta, timezone
from typing import Optional

from database.db_config import get_db_connection, USE_SQLITE

VERIFY_PREFIX = "verify:"
TWO_FACTOR_PREFIX = "2fa:"


def generate_numeric_pin(length: int = 6) -> str:
    """Generate a cryptographically random numeric PIN."""
    return "".join(secrets.choice(string.digits) for _ in range(length))


def generate_reset_token() -> str:
    """Generate an opaque, URL-safe password reset token."""
    return secrets.token_urlsafe(32)


def _expires_at(ttl_minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)).isoformat()


def _is_expired(value: str) -> bool:
    try:
        expiry = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return True
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) >= expiry


def _issue(email: str, purpose: str, token: str, ttl_minutes: int) -> str:
    """Invalidate older codes for this email/purpose, then store a new one."""
    expires = _expires_at(ttl_minutes)
    with get_db_connection() as conn:
        if not conn:
            raise RuntimeError("Database is unavailable")
        try:
            cursor = conn.cursor()
            if USE_SQLITE:
                cursor.execute(
                    "DELETE FROM auth_tokens WHERE email = ? AND purpose = ?",
                    (email, purpose),
                )
                cursor.execute(
                    """INSERT INTO auth_tokens
                       (email, purpose, token, expires_at, used)
                       VALUES (?, ?, ?, ?, 0)""",
                    (email, purpose, token, expires),
                )
            else:
                cursor.execute(
                    "DELETE FROM auth_tokens WHERE email = %s AND purpose = %s",
                    (email, purpose),
                )
                cursor.execute(
                    """INSERT INTO auth_tokens
                       (email, purpose, token, expires_at, used)
                       VALUES (%s, %s, %s, %s, FALSE)""",
                    (email, purpose, token, expires),
                )
            conn.commit()
        finally:
            cursor.close()
    return token


def issue_verification_pin(email: str, ttl_minutes: int = 24 * 60) -> str:
    """Create and return a 6-digit email verification PIN."""
    pin = generate_numeric_pin()
    # Prefix + email keeps the unique token safe from collisions between users.
    _issue(email, "verify", f"{VERIFY_PREFIX}{email}:{pin}", ttl_minutes)
    return pin


def issue_reset_token(email: str, ttl_minutes: int = 30) -> str:
    """Create and return a password reset token for a link-based flow."""
    return _issue(email, "reset", generate_reset_token(), ttl_minutes)


def _consume(token: str, purpose: str, email: Optional[str] = None) -> Optional[str]:
    """Validate a code, mark it used, and return the associated email."""
    with get_db_connection() as conn:
        if not conn:
            return None
        try:
            cursor = conn.cursor()
            if email is not None:
                if USE_SQLITE:
                    cursor.execute(
                        """SELECT id, email, expires_at, used FROM auth_tokens
                           WHERE token = ? AND purpose = ? AND email = ?""",
                        (token, purpose, email),
                    )
                else:
                    cursor.execute(
                        """SELECT id, email, expires_at, used FROM auth_tokens
                           WHERE token = %s AND purpose = %s AND email = %s""",
                        (token, purpose, email),
                    )
            else:
                if USE_SQLITE:
                    cursor.execute(
                        """SELECT id, email, expires_at, used FROM auth_tokens
                           WHERE token = ? AND purpose = ?""",
                        (token, purpose),
                    )
                else:
                    cursor.execute(
                        """SELECT id, email, expires_at, used FROM auth_tokens
                           WHERE token = %s AND purpose = %s""",
                        (token, purpose),
                    )

            row = cursor.fetchone()
            if not row:
                return None
            if USE_SQLITE:
                row_id, owner, expires, used = row[0], row[1], row[2], row[3]
            else:
                row_id, owner, expires, used = row["id"], row["email"], row["expires_at"], row["used"]

            if used or _is_expired(expires):
                return None

            if USE_SQLITE:
                cursor.execute("UPDATE auth_tokens SET used = 1 WHERE id = ?", (row_id,))
            else:
                cursor.execute("UPDATE auth_tokens SET used = TRUE WHERE id = %s", (row_id,))
            conn.commit()
            return owner
        except Exception:
            return None
        finally:
            cursor.close()


def consume_verification_pin(email: str, pin: str) -> bool:
    """Return True only for a valid, unused, unexpired verification PIN."""
    return _consume(f"{VERIFY_PREFIX}{email}:{pin}", "verify", email) is not None


def consume_reset_token(token: str) -> Optional[str]:
    """Return the email for a valid reset token, or None if invalid/expired."""
    return _consume(token, "reset")


def issue_oauth_state(ttl_minutes: int = 10) -> str:
    """Create a short-lived, one-time CSRF state value for an OAuth redirect."""
    return _issue("oauth", "oauth", generate_reset_token(), ttl_minutes)


def consume_oauth_state(state: str) -> bool:
    """Validate and consume an OAuth state value."""
    return _consume(state, "oauth", "oauth") is not None


def issue_2fa_code(email: str, ttl_minutes: int = 10) -> str:
    """Create a short-lived, one-time 2FA login code."""
    code = generate_numeric_pin()
    _issue(email, "2fa", f"{TWO_FACTOR_PREFIX}{email}:{code}", ttl_minutes)
    return code


def consume_2fa_code(email: str, code: str) -> bool:
    """Return True only for a valid, unused, unexpired 2FA login code."""
    return _consume(f"{TWO_FACTOR_PREFIX}{email}:{code}", "2fa", email) is not None
