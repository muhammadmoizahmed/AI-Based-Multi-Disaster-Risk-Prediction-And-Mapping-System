"""Authenticated self-service routes: profile, history, alerts and 2FA."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool

from database.db_app_data import (
    get_alerts,
    get_user_history,
    log_action,
    mark_alert_read,
    mark_all_alerts_read,
    schedule_risk_refresh,
    seed_alerts_from_live_data,
)
from database.db_users import get_user_by_email, update_user
from models.auth_models import ChangePasswordData
from utils.dependencies import get_current_user
from utils.security import verify_password

router = APIRouter(tags=["User"])


def _strength_error(password: str) -> Optional[str]:
    if len(password) < 8:
        return "Password must be at least 8 characters long"
    if not any(ch.isupper() for ch in password):
        return "Password must include at least one uppercase letter"
    if not any(ch.isdigit() for ch in password):
        return "Password must include at least one number"
    if not any(not ch.isalnum() for ch in password):
        return "Password must include at least one special character"
    return None


def _public_profile(user: dict) -> dict:
    return {
        "id": user["id"],
        "name": user["name"],
        "email": user["email"],
        "role": user["role"],
        "phone": user.get("phone") or "",
        "location": user.get("location") or "",
        "profile_picture": user.get("profile_picture") or "",
        "two_factor_enabled": bool(user.get("two_factor_enabled")),
        "status": user.get("status"),
        "created_at": str(user["created_at"]) if user.get("created_at") else None,
        "last_active": str(user["last_active"]) if user.get("last_active") else None,
    }


@router.get("/api/user/profile")
async def get_profile(current_user: dict = Depends(get_current_user)):
    return {"success": True, "user": _public_profile(current_user)}


@router.get("/api/user/settings")
async def get_settings(current_user: dict = Depends(get_current_user)):
    """Profile-backed defaults; replaces browser-only settings state."""
    profile = _public_profile(current_user)
    return {
        "success": True,
        "default_location": profile["location"],
        "two_factor_enabled": profile["two_factor_enabled"],
        "user": profile,
    }


@router.put("/api/user/profile")
async def update_profile(data: dict, current_user: dict = Depends(get_current_user)):
    allowed = {"name", "phone", "location", "profile_picture"}
    changes = {key: data[key] for key in allowed if key in data}
    if not changes:
        raise HTTPException(status_code=400, detail="No profile fields provided")

    ok = update_user(
        email=current_user["email"],
        name=changes.get("name"),
        phone=changes.get("phone"),
        location=changes.get("location"),
        profile_picture=changes.get("profile_picture"),
    )
    if not ok:
        raise HTTPException(status_code=500, detail="Could not update profile")
    log_action(current_user, "profile_updated", ", ".join(sorted(changes)))
    refreshed = get_user_by_email(current_user["email"])
    return {"success": True, "user": _public_profile(refreshed)}


@router.post("/api/user/password")
async def change_password(data: ChangePasswordData, current_user: dict = Depends(get_current_user)):
    if not verify_password(data.current_password, current_user.get("password")):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    error = _strength_error(data.new_password)
    if error:
        raise HTTPException(status_code=400, detail=error)
    if not update_user(email=current_user["email"], password=data.new_password):
        raise HTTPException(status_code=500, detail="Could not change password")
    log_action(current_user, "password_changed")
    return {"success": True, "message": "Password changed successfully"}


@router.post("/api/user/2fa")
async def toggle_2fa(data: dict, current_user: dict = Depends(get_current_user)):
    """Enable/disable email-based two-factor authentication for this account."""
    enabled = bool(data.get("enabled"))
    if not verify_password(str(data.get("password") or ""), current_user.get("password")):
        raise HTTPException(status_code=400, detail="Password is required to change 2FA")
    if not update_user(email=current_user["email"], two_factor_enabled=enabled):
        raise HTTPException(status_code=500, detail="Could not update 2FA setting")
    log_action(current_user, "2fa_enabled" if enabled else "2fa_disabled")
    return {
        "success": True,
        "two_factor_enabled": enabled,
        "message": "Two-factor authentication enabled" if enabled else "Two-factor authentication disabled",
    }


@router.post("/api/user/test-email")
async def test_email(current_user: dict = Depends(get_current_user)):
    """Send a test email to the signed-in user to confirm SMTP delivery."""
    try:
        from services.email_service import send_test_email, smtp_configured
    except ImportError:
        from backend.services.email_service import send_test_email, smtp_configured
    if not smtp_configured():
        return {"success": False, "message": "SMTP is not configured on the server."}
    email = current_user.get("email")
    if not email:
        return {"success": False, "message": "Your account has no email address."}
    sent = await run_in_threadpool(send_test_email, email, current_user.get("name") or "there")
    return {
        "success": bool(sent),
        "message": "Test email sent to your address." if sent else "Could not send the test email. SMTP login failed - check the server SMTP settings.",
    }


@router.get("/api/user/history")
async def history(
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
):
    records = get_user_history(current_user["id"], limit=limit)
    return {"success": True, "count": len(records), "history": records}


@router.get("/api/user/activity")
async def activity(current_user: dict = Depends(get_current_user)):
    """Real activity counters for the profile page (no random numbers)."""
    history = get_user_history(current_user["id"], limit=200)
    alerts = get_alerts(current_user["id"], limit=200)
    return {
        "success": True,
        "predictions": len(history),
        "earthquake_predictions": sum(1 for item in history if item["type"] == "earthquake"),
        "flood_predictions": sum(1 for item in history if item["type"] == "flood"),
        "alerts": len(alerts),
        "unread_alerts": sum(1 for item in alerts if not item["is_read"]),
    }


@router.get("/api/alerts")
async def alerts(
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
):
    seed_alerts_from_live_data()
    schedule_risk_refresh()
    items = get_alerts(current_user["id"], limit=limit)
    return {
        "success": True,
        "count": len(items),
        "unread_count": sum(1 for item in items if not item["is_read"]),
        "alerts": items,
    }


@router.post("/api/alerts/read-all")
async def read_all_alerts(current_user: dict = Depends(get_current_user)):
    updated = mark_all_alerts_read(current_user["id"])
    log_action(current_user, "alerts_marked_read", f"count={updated}")
    return {"success": True, "updated": updated}


@router.post("/api/alerts/{alert_id}/read")
async def read_alert(alert_id: int, current_user: dict = Depends(get_current_user)):
    if not mark_alert_read(alert_id, current_user["id"]):
        raise HTTPException(status_code=404, detail="Alert not found")
    return {"success": True}
