"""
Admin routes for user management and live system monitoring.
"""
import os
from datetime import datetime, timezone
from time import perf_counter
from typing import Optional

from fastapi import APIRouter, Depends, Request

from database.db_config import USE_SQLITE, get_db_connection
from database.db_users import (
    get_all_users,
    get_user_by_id,
    update_user,
    delete_user,
    search_users,
    get_user_count,
    get_user_by_email,
)
from utils.dependencies import admin_only


router = APIRouter(prefix="/api/admin", tags=["Admin"])


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _count_table(cursor, table: str) -> int:
    try:
        cursor.execute(f"SELECT COUNT(*) FROM {table}")
        row = cursor.fetchone()
        if row is None:
            return 0
        return int(row[0] if not isinstance(row, dict) else list(row.values())[0])
    except Exception:
        return 0


def _recent_predictions(limit: int = 5) -> list[dict]:
    rows: list[dict] = []
    with get_db_connection() as conn:
        if not conn:
            return rows
        cursor = conn.cursor()
        for table, label in (("wildfire_predictions", "Wildfire"), ("earthquake_predictions", "Earthquake")):
            try:
                q = (
                    f"SELECT id, probability, predicted, prediction_timestamp, '{label}' AS type FROM {table} ORDER BY id DESC LIMIT ?"
                    if USE_SQLITE
                    else f"SELECT id, probability, predicted, prediction_timestamp, '{label}' AS type FROM {table} ORDER BY id DESC LIMIT %s"
                )
                cursor.execute(q, (limit,))
                for row in cursor.fetchall():
                    item = dict(row)
                    rows.append({
                        "id": item.get("id"),
                        "type": item.get("type"),
                        "probability": item.get("probability"),
                        "predicted": bool(item.get("predicted")),
                        "timestamp": str(item.get("prediction_timestamp") or ""),
                    })
            except Exception:
                pass
    rows.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
    return rows[:limit]


@router.get("/users")
async def get_admin_users(page: int = 1, search: Optional[str] = None, current_user: dict = Depends(admin_only)):
    try:
        if search:
            users = search_users(search)
        else:
            users = get_all_users()

        items_per_page = 10
        start = (page - 1) * items_per_page
        paginated_users = users[start:start + items_per_page]

        return {
            "success": True,
            "users": paginated_users,
            "total_users": len(users),
            "current_page": page,
            "total_pages": (len(users) + items_per_page - 1) // items_per_page
        }
    except Exception as e:
        print(f"Error fetching users: {e}")
        return {"success": False, "message": str(e), "users": []}


@router.get("/users/{user_id}")
async def get_single_user(user_id: int, current_user: dict = Depends(admin_only)):
    try:
        user = get_user_by_id(user_id)
        return {"success": True, "user": user}
    except Exception as e:
        return {"success": False, "message": str(e)}


@router.put("/users/{user_id}")
async def update_user_route(user_id: int, request: dict, current_user: dict = Depends(admin_only)):
    try:
        success = update_user(
            user_id=user_id,
            name=request.get('name'),
            email=request.get('email'),
            role=request.get('role'),
            phone=request.get('phone'),
            location=request.get('location'),
            status=request.get('status')
        )
        return {"success": success}
    except Exception as e:
        return {"success": False, "message": str(e)}


@router.delete("/users/{user_id}")
async def delete_user_endpoint(user_id: int, current_user: dict = Depends(admin_only)):
    try:
        success = delete_user(user_id)
        return {"success": success}
    except Exception as e:
        return {"success": False, "message": str(e)}


@router.get("/metrics")
async def admin_metrics(current_user: dict = Depends(admin_only)):
    from database.db_app_data import get_admin_metrics

    metrics = get_admin_metrics()
    models = {}
    try:
        from services.earthquake_service import model_info as earthquake_model_info
        models["earthquake"] = {"available": True, "version": earthquake_model_info()["model"]["version"]}
    except Exception as exc:
        models["earthquake"] = {"available": False, "error": type(exc).__name__}
    try:
        from services.flood_lstm_service import model_info as flood_model_info
        models["flood_lstm"] = {"available": True, "version": flood_model_info()["model"]["version"]}
    except Exception as exc:
        models["flood_lstm"] = {"available": False, "error": type(exc).__name__}
    return {"success": True, **metrics, "models": models}


@router.get("/dashboard")
async def admin_dashboard(current_user: dict = Depends(admin_only)):
    """Live admin dashboard stats."""
    try:
        from services.earthquake_service import model_info as eq_info
        from services.wildfire_service import model_info as wf_info
        from services.flood_lstm_service import model_info as flood_info
    except Exception:
        eq_info = wf_info = flood_info = lambda: {}

    def safe(fn):
        try:
            return fn()
        except Exception as e:
            return {"error": str(e)}

    earthquake = safe(eq_info)
    wildfire = safe(wf_info)
    flood = safe(flood_info)

    user_count = get_user_count()
    recent_users = get_all_users()[:5]

    prediction_counts = {"earthquake": 0, "wildfire": 0, "flood": 0}
    with get_db_connection() as conn:
        if conn:
            cursor = conn.cursor()
            prediction_counts["earthquake"] = _count_table(cursor, "earthquake_predictions")
            prediction_counts["wildfire"] = _count_table(cursor, "wildfire_predictions")
            # flood may be file/json based
    prediction_counts["total"] = sum(prediction_counts.values())

    return {
        "success": True,
        "generated_at": _utc_now(),
        "users": {"total": user_count, "recent": recent_users},
        "predictions": prediction_counts,
        "recent_predictions": _recent_predictions(limit=8),
        "models": {
            "earthquake": {
                "status": "active" if not earthquake.get("error") else "unavailable",
                "version": (earthquake.get("model") or {}).get("version"),
                "metrics": earthquake.get("metrics") or {},
            },
            "wildfire": {
                "status": "active" if not wildfire.get("error") else "unavailable",
                "version": (wildfire.get("model") or {}).get("version"),
                "name": (wildfire.get("model") or {}).get("name"),
                "metrics": wildfire.get("metrics") or {},
            },
            "flood_lstm": {
                "status": "active" if not flood.get("error") else "unavailable",
                "version": (flood.get("model") or {}).get("version"),
                "metrics": flood.get("metrics") or {},
            },
        },
    }


@router.get("/models")
async def admin_models(current_user: dict = Depends(admin_only)):
    from services.earthquake_service import model_info as eq_info
    from services.wildfire_service import model_info as wf_info
    from services.flood_lstm_service import model_info as flood_info

    def safe(fn):
        try:
            return {"success": True, **fn()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    return {
        "success": True,
        "generated_at": _utc_now(),
        "models": {
            "earthquake": safe(eq_info),
            "wildfire_cnn": safe(wf_info),
            "flood_lstm": safe(flood_info),
        },
    }


@router.get("/health")
async def admin_health(current_user: dict = Depends(admin_only)):
    """Live health checks for internal APIs/services used by admin pages."""
    from services.earthquake_service import model_info as eq_info
    from services.wildfire_service import model_info as wf_info
    from services.flood_lstm_service import model_info as flood_info
    from services.wildfire_satellite import fetch_active_fire_events

    checks = []

    def check(name, fn):
        start = perf_counter()
        try:
            result = fn()
            ms = int((perf_counter() - start) * 1000)
            checks.append({"name": name, "status": "ok", "latency_ms": ms, "detail": result})
        except Exception as e:
            ms = int((perf_counter() - start) * 1000)
            checks.append({"name": name, "status": "error", "latency_ms": ms, "detail": str(e)})

    check("Earthquake model", lambda: (eq_info().get("model") or {}).get("version"))
    check("Wildfire CNN model", lambda: (wf_info().get("model") or {}).get("version"))
    check("Flood LSTM model", lambda: (flood_info().get("model") or {}).get("version"))
    check("NASA FIRMS hotspots", lambda: {"source": fetch_active_fire_events(limit=1, days=1).get("source")})

    # DB check
    start = perf_counter()
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT 1")
            cursor.fetchone()
        checks.append({"name": "Database", "status": "ok", "latency_ms": int((perf_counter()-start)*1000), "detail": "connected"})
    except Exception as e:
        checks.append({"name": "Database", "status": "error", "latency_ms": int((perf_counter()-start)*1000), "detail": str(e)})

    ok = sum(1 for c in checks if c["status"] == "ok")
    return {
        "success": True,
        "generated_at": _utc_now(),
        "summary": {"ok": ok, "total": len(checks), "all_ok": ok == len(checks)},
        "checks": checks,
    }


@router.get("/logs")
async def admin_logs(limit: int = 50, current_user: dict = Depends(admin_only)):
    limit = max(1, min(int(limit), 200))
    logs = []
    with get_db_connection() as conn:
        if conn:
            cursor = conn.cursor()
            for table, label in (("wildfire_predictions", "Wildfire prediction"), ("earthquake_predictions", "Earthquake prediction")):
                try:
                    q = (f"SELECT id, probability, predicted, prediction_timestamp FROM {table} ORDER BY id DESC LIMIT ?" if USE_SQLITE
                         else f"SELECT id, probability, predicted, prediction_timestamp FROM {table} ORDER BY id DESC LIMIT %s")
                    cursor.execute(q, (limit,))
                    for row in cursor.fetchall():
                        item = dict(row)
                        prob = item.get('probability')
                        logs.append({"time": str(item.get("prediction_timestamp") or ""), "level": "INFO", "source": label,
                                     "message": f"{label} #{item.get('id')} predicted={bool(item.get('predicted'))} probability={prob}"})
                except Exception:
                    pass
            try:
                q = ("SELECT id, name, email, role, created_at FROM users ORDER BY id DESC LIMIT ?" if USE_SQLITE
                     else "SELECT id, name, email, role, created_at FROM users ORDER BY id DESC LIMIT %s")
                cursor.execute(q, (limit,))
                for row in cursor.fetchall():
                    item = dict(row)
                    logs.append({"time": str(item.get("created_at") or ""), "level": "INFO", "source": "User",
                                 "message": f"User #{item.get('id')} {item.get('email')} role={item.get('role')} registered"})
            except Exception:
                pass
    logs.sort(key=lambda x: x.get("time", ""), reverse=True)
    return {"success": True, "count": len(logs[:limit]), "logs": logs[:limit], "generated_at": _utc_now()}


CONFIG_PATH = os.path.join(os.path.dirname(__file__), '..', 'data', 'admin_config.json')


@router.get("/config")
async def get_admin_config(current_user: dict = Depends(admin_only)):
    import json
    defaults = {
        "earthquake": {"magnitude_threshold": 4.0, "alert_radius_km": 100, "sensitivity": "medium"},
        "flood": {"rainfall_threshold_mm": 100, "river_level_threshold_m": 5.0, "sensitivity": "medium"},
        "wildfire": {"temperature_threshold_c": 35, "wind_speed_threshold_kmh": 25, "sensitivity": "medium"},
        "firms": {"map_key_configured": bool((os.getenv('FIRMS_MAP_KEY') or os.getenv('firms_map_key'))), "source": os.getenv('FIRMS_SOURCE', 'VIIRS_SNPP_NRT'), "days": int(os.getenv('FIRMS_DAYS', '2'))}
    }
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                defaults.update(saved)
    except Exception:
        pass
    return {"success": True, "config": defaults}


@router.put("/config")
async def save_admin_config(request: dict, current_user: dict = Depends(admin_only)):
    import json
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(request, f, indent=2)
    return {"success": True, "message": "Config saved", "config": request}


@router.post("/change-password")
async def admin_change_password(request: dict, current_user: dict = Depends(admin_only)):
    from utils.security import hash_password
    current = request.get("current_password") or request.get("currentPassword") or ""
    new = request.get("new_password") or request.get("newPassword") or ""
    confirm = request.get("confirm_password") or request.get("confirmPassword") or new
    if not current or not new:
        return {"success": False, "message": "Current and new password required"}
    if new != confirm:
        return {"success": False, "message": "Passwords do not match"}
    if len(new) < 8:
        return {"success": False, "message": "Password must be at least 8 characters"}
    email = current_user.get("email")
    stored = get_user_by_email(email)
    if not stored or hash_password(current) != stored.get("password"):
        return {"success": False, "message": "Current password is incorrect"}
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            q = "UPDATE users SET password=? WHERE email=?" if USE_SQLITE else "UPDATE users SET password=%s WHERE email=%s"
            cursor.execute(q, (hash_password(new), email))
            conn.commit()
        return {"success": True, "message": "Password updated"}
    except Exception as e:
        return {"success": False, "message": str(e)}
