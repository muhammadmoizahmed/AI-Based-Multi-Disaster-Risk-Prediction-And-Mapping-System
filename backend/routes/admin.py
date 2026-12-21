"""Admin routes for user management, monitoring, logs and configuration."""

from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from database.db_app_data import (
    DEFAULT_CONFIG,
    add_moderator,
    get_admin_metrics,
    get_audit_logs,
    get_config,
    get_moderators,
    log_action,
    remove_moderator,
    save_config,
)
from database.db_config import test_connection
from database.db_users import (
    delete_user,
    get_all_users,
    create_user,
    get_user_by_email,
    get_user_by_id,
    search_users,
    update_user,
)
from services.gemini_service import GEMINI_API_KEY
from services.email_service import SMTP_EMAIL, SMTP_PASSWORD
from services.weather_service import is_api_key_configured
from utils.dependencies import admin_only
from utils.security import verify_password

router = APIRouter(prefix="/api/admin", tags=["Admin"])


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


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

_VALID_ROLES = {"user", "moderator", "admin"}
_VALID_STATUSES = {"active", "pending", "suspended"}


@router.post("/users")
async def admin_create_user(
    payload: dict,
    request: Request,
    current_user: dict = Depends(admin_only),
):
    name = str(payload.get("name") or "").strip()
    email = str(payload.get("email") or "").strip()
    password = str(payload.get("password") or "")
    role = str(payload.get("role") or "user").strip()
    status = str(payload.get("status") or "active").strip()

    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
    if "@" not in email:
        raise HTTPException(status_code=400, detail="A valid email address is required")
    if role not in _VALID_ROLES:
        raise HTTPException(status_code=400, detail="Invalid role")
    if status not in _VALID_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status")
    if get_user_by_email(email):
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    error = _strength_error(password)
    if error:
        raise HTTPException(status_code=400, detail=error)

    created = create_user(
        name=name,
        email=email,
        password=password,
        role=role,
        phone=str(payload.get("phone") or "").strip(),
        location=str(payload.get("location") or "").strip(),
        ip_address=request.client.host if request.client else "",
        provider="local",
        status=status,
    )
    if not created:
        raise HTTPException(status_code=500, detail="Could not create user")
    log_action(current_user, "user_created", f"email={email} role={role}")
    created_row = get_user_by_email(email) or {}
    user = get_user_by_id(created_row.get("id")) if created_row.get("id") else created_row
    user = user or {}
    user.pop("password", None)
    return {"success": True, "user": user}


@router.get("/users")
async def get_admin_users(page: int = 1, search: Optional[str] = None, current_user: dict = Depends(admin_only)):
    try:
        page = max(1, page)
        query = (search or "").strip()
        users = search_users(query) if query else get_all_users()

        items_per_page = 10
        start = (page - 1) * items_per_page
        paginated_users = users[start:start + items_per_page]

        return {
            "success": True,
            "users": paginated_users,
            "total_users": len(users),
            "current_page": page,
            "total_pages": max(1, (len(users) + items_per_page - 1) // items_per_page),
        }
    except Exception as e:
        return {"success": False, "message": str(e), "users": []}


@router.get("/users/{user_id}")
async def get_single_user(user_id: int, current_user: dict = Depends(admin_only)):
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return {"success": True, "user": user, "protected": user["id"] == current_user.get("id")}


@router.put("/users/{user_id}")
async def update_user_route(
    user_id: int,
    request: dict,
    current_user: dict = Depends(admin_only),
):
    existing = get_user_by_id(user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="User not found")

    role = request.get("role")
    status = request.get("status")
    email = request.get("email")
    if role is not None and role not in _VALID_ROLES:
        raise HTTPException(status_code=400, detail="Invalid role")
    if status is not None and status not in _VALID_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status")
    if email is not None and "@" not in str(email):
        raise HTTPException(status_code=400, detail="A valid email address is required")

    # An admin must not be able to demote or deactivate their own account.
    if user_id == current_user.get("id"):
        if role is not None and role != "admin":
            raise HTTPException(status_code=400, detail="You cannot change your own admin role")
        if status is not None and status != "active":
            raise HTTPException(status_code=400, detail="You cannot deactivate your own account")

    try:
        success = update_user(
            user_id=user_id,
            name=request.get("name"),
            email=email,
            role=role,
            phone=request.get("phone"),
            location=request.get("location"),
            status=status,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not success:
        raise HTTPException(status_code=400, detail="Could not update user. The email may already be in use.")
    log_action(current_user, "user_updated", f"id={user_id}")
    return {"success": True, "user": get_user_by_id(user_id)}


@router.delete("/users/{user_id}")
async def delete_user_endpoint(user_id: int, current_user: dict = Depends(admin_only)):
    if user_id == current_user.get("id"):
        raise HTTPException(status_code=400, detail="You cannot delete your own account")
    if not get_user_by_id(user_id):
        raise HTTPException(status_code=404, detail="User not found")
    success = delete_user(user_id)
    if not success:
        raise HTTPException(status_code=500, detail="Could not delete user")
    log_action(current_user, "user_deleted", f"id={user_id}")
    return {"success": True}


# ---------------------------------------------------------------------------
# Dashboard, logs and configuration
# ---------------------------------------------------------------------------

@router.get("/metrics")
async def admin_metrics(current_user: dict = Depends(admin_only)):
    metrics = get_admin_metrics()
    models = {}
    try:
        from services.earthquake_service import model_info as earthquake_model_info
        models["earthquake"] = {
            "available": True,
            "version": earthquake_model_info()["model"]["version"],
        }
    except Exception as exc:
        models["earthquake"] = {"available": False, "error": type(exc).__name__}
    try:
        from services.flood_lstm_service import model_info as flood_model_info
        models["flood_lstm"] = {
            "available": True,
            "version": flood_model_info()["model"]["version"],
        }
    except Exception as exc:
        models["flood_lstm"] = {"available": False, "error": type(exc).__name__}
    return {"success": True, **metrics, "models": models}


@router.get("/logs")
async def admin_logs(
    limit: int = 100,
    action: Optional[str] = None,
    current_user: dict = Depends(admin_only),
):
    limit = max(1, min(limit, 500))
    logs = get_audit_logs(limit=limit, action=action)
    return {"success": True, "count": len(logs), "logs": logs}


@router.get("/config")
async def admin_get_config(current_user: dict = Depends(admin_only)):
    config = get_config()
    return {"success": True, "config": config, "defaults": DEFAULT_CONFIG}


@router.put("/config")
async def admin_save_config(request: dict, current_user: dict = Depends(admin_only)):
    config = save_config(request)
    log_action(current_user, "config_updated", ", ".join(sorted(request.keys())))
    return {"success": True, "config": config}


@router.get("/api-monitor")
async def admin_api_monitor(current_user: dict = Depends(admin_only)):
    """Real health checks — no simulated latency or invented endpoints."""
    checks = []

    def record(name: str, endpoint: str, fn):
        started = time.perf_counter()
        try:
            result = fn()
            if isinstance(result, dict) and result.get("success") is False:
                raise RuntimeError(result.get("message", "unhealthy"))
            status = "online"
            detail = "OK"
        except Exception as exc:
            status = "offline"
            detail = type(exc).__name__
        latency = int((time.perf_counter() - started) * 1000)
        checks.append(
            {
                "name": name,
                "endpoint": endpoint,
                "status": status,
                "latency_ms": latency,
                "detail": detail,
            }
        )

    record("Database", "/api/db/test", test_connection)
    record("Earthquake model", "/api/earthquake/model-info", lambda: (
        __import__("services.earthquake_service", fromlist=["model_info"]).model_info()
    ))
    record("Flood LSTM model", "/api/flood-lstm/model-info", lambda: (
        __import__("services.flood_lstm_service", fromlist=["model_info"]).model_info()
    ))
    record("Weather API", "/api/weather/config", lambda: (
        {"success": is_api_key_configured()}
    ))
    record("Gemini AI", "/api/ai/chat", lambda: {"success": bool(GEMINI_API_KEY)})
    record("Email delivery", "/api/auth/forgot-password", lambda: (
        {"success": bool(SMTP_EMAIL and SMTP_PASSWORD)}
    ))

    return {
        "success": True,
        "checks": checks,
        "online": sum(1 for item in checks if item["status"] == "online"),
        "total": len(checks),
    }


# ---------------------------------------------------------------------------
# Password and moderators
# ---------------------------------------------------------------------------

@router.post("/change-password")
async def admin_change_password(
    data: dict,
    request: Request,
    current_user: dict = Depends(admin_only),
):
    # Accept both snake_case and the camelCase payload used by the admin UI.
    current_password = data.get("current_password") or data.get("currentPassword") or ""
    new_password = data.get("new_password") or data.get("newPassword") or ""
    if not verify_password(current_password, current_user.get("password")):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    error = _strength_error(new_password)
    if error:
        raise HTTPException(status_code=400, detail=error)
    if not update_user(email=current_user["email"], password=new_password):
        raise HTTPException(status_code=500, detail="Could not change password")
    log_action(
        current_user,
        "admin_password_changed",
        ip_address=request.client.host if request.client else None,
    )
    return {"success": True, "message": "Password changed successfully"}


@router.get("/moderators")
async def admin_moderators(current_user: dict = Depends(admin_only)):
    moderators = get_moderators()
    return {"success": True, "count": len(moderators), "moderators": moderators}


@router.post("/moderators")
async def admin_add_moderator(
    request: dict,
    current_user: dict = Depends(admin_only),
):
    email = str(request.get("email") or "").strip()
    if not email:
        raise HTTPException(status_code=400, detail="email is required")
    user = get_user_by_email(email)
    if not user:
        password = request.get("password")
        error = _strength_error(str(password or ""))
        if error:
            raise HTTPException(status_code=400, detail=error)
        created = create_user(
            name=str(request.get("name") or email.split("@")[0]),
            email=email,
            password=password,
            role="moderator",
            status="active",
        )
        if not created:
            raise HTTPException(status_code=500, detail="Could not create moderator")
        log_action(current_user, "moderator_added", email)
        return {"success": True, "message": "Moderator created", "email": email}
    if user.get("role") == "admin":
        raise HTTPException(status_code=400, detail="Admin accounts cannot be converted to moderators")
    if not add_moderator(email):
        raise HTTPException(status_code=500, detail="Could not add moderator")
    log_action(current_user, "moderator_added", email)
    return {"success": True, "message": "Moderator added", "email": email}


@router.delete("/moderators/{user_id}")
async def admin_remove_moderator(
    user_id: int,
    current_user: dict = Depends(admin_only),
):
    if not remove_moderator(user_id):
        raise HTTPException(status_code=404, detail="Moderator not found")
    log_action(current_user, "moderator_removed", f"id={user_id}")
    return {"success": True}
