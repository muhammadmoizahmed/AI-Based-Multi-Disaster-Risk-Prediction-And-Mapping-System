"""Database helpers for alerts, user history, admin config and audit logs."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Optional

from database.db_config import get_db_connection, USE_SQLITE

logger = logging.getLogger("disasterguard.database")

DEFAULT_CONFIG = {
    "site_name": "DisasterGuard",
    "maintenance_mode": False,
    "alert_threshold": "high",
    "auto_refresh_seconds": 60,
    "email_alerts": True,
    "sms_alerts": False,
}

CONFIG_KEYS = set(DEFAULT_CONFIG)


def _ph(value):
    """Return the current dialect's parameter placeholder."""
    return "?" if USE_SQLITE else "%s"


def _rows(cursor):
    rows = cursor.fetchall()
    return [dict(row) if not USE_SQLITE else dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------

def get_alerts(user_id: int, limit: int = 50):
    with get_db_connection() as conn:
        if not conn:
            return []
        try:
            cursor = conn.cursor()
            p = _ph(None)
            cursor.execute(
                f"""SELECT id, type, message, severity, location, created_at, is_read
                    FROM alerts
                    WHERE user_id = {p} OR user_id IS NULL
                    ORDER BY created_at DESC
                    LIMIT {_ph(limit)}""",
                (user_id, limit),
            )
            rows = _rows(cursor)
            return [
                {**row, "is_read": bool(row["is_read"])}
                for row in rows
            ]
        except Exception:
            logger.exception("Failed to load alerts")
            return []
        finally:
            cursor.close()


def _email_alert_recipients(alert_type, message, severity, location, user_id) -> None:
    """Send an alert email to the affected user(s) through SMTP.

    Runs in a background thread from ``create_alert`` so a slow or unavailable
    SMTP server never delays the request that created the alert.
    """
    try:
        from services.email_service import send_alert_email, smtp_configured
    except ImportError:
        from backend.services.email_service import send_alert_email, smtp_configured
    if not smtp_configured():
        return
    try:
        from database.db_users import get_all_users, get_user_by_id
    except ImportError:
        from backend.database.db_users import get_all_users, get_user_by_id

    if user_id is not None:
        user = get_user_by_id(user_id)
        recipients = [user] if user else []
    else:
        recipients = [
            u for u in get_all_users()
            if u and u.get("email") and str(u.get("status") or "active").lower() == "active"
        ]
    for user in recipients:
        email = (user or {}).get("email")
        if not email:
            continue
        try:
            send_alert_email(email, user.get("name") or "there", alert_type, message, severity, location)
        except Exception:
            logger.exception("Alert email failed for %s", email)


def create_alert(
    type: str,
    message: str,
    severity: str = "moderate",
    location: str = "",
    user_id: Optional[int] = None,
    notify: bool = True,
) -> bool:
    with get_db_connection() as conn:
        if not conn:
            return False
        try:
            cursor = conn.cursor()
            p = _ph(None)
            cursor.execute(
                f"""INSERT INTO alerts (user_id, type, message, severity, location, is_read)
                    VALUES ({p}, {p}, {p}, {p}, {p}, {0 if USE_SQLITE else 'FALSE'})""",
                (user_id, type, message, severity, location),
            )
            conn.commit()
        except Exception:
            logger.exception("Failed to create alert")
            return False
        finally:
            cursor.close()
    if notify and os.getenv("ALERT_EMAILS_ENABLED", "true").lower() in {"1", "true", "yes"}:
        threading.Thread(
            target=_email_alert_recipients,
            args=(type, message, severity, location, user_id),
            daemon=True,
        ).start()
    return True


RISK_ALERT_WINDOW_HOURS = 24
RISK_REFRESH_SECONDS = 10 * 60
_LAST_RISK_REFRESH = 0.0
_risk_refresh_lock = threading.Lock()
_risk_refresh_run = threading.Lock()


def _recent_alert_exists(alert_type: str, location: str, message: str, hours: int = RISK_ALERT_WINDOW_HOURS) -> bool:
    """Whether the same alert was already raised recently (dedupe)."""
    with get_db_connection() as conn:
        if not conn:
            return False
        cursor = conn.cursor()
        try:
            p = _ph(None)
            if USE_SQLITE:
                cursor.execute(
                    f"""SELECT 1 FROM alerts
                        WHERE type = {p} AND location = {p} AND message = {p}
                          AND created_at >= datetime('now', {p}) LIMIT 1""",
                    (alert_type, location, message, f'-{int(hours)} hours'),
                )
            else:
                cursor.execute(
                    f"""SELECT 1 FROM alerts
                        WHERE type = {p} AND location = {p} AND message = {p}
                          AND created_at >= NOW() - INTERVAL '{int(hours)} hours' LIMIT 1""",
                    (alert_type, location, message),
                )
            return cursor.fetchone() is not None
        except Exception:
            logger.exception("Alert dedupe check failed")
            return False
        finally:
            cursor.close()


def _raise_alert(alert_type: str, message: str, severity: str, location: str) -> Optional[dict]:
    """Create one deduplicated alert and return it (or None if a duplicate)."""
    if _recent_alert_exists(alert_type, location, message):
        return None
    if not create_alert(alert_type, message, severity, location, notify=False):
        return None
    return {"type": alert_type, "message": message, "severity": severity, "location": location}


def _email_alert_digest(alerts: list) -> None:
    """Email one digest of new alerts to every user address in the database."""
    if not alerts:
        return
    try:
        from services.email_service import send_alert_digest_email, smtp_configured
    except ImportError:
        from backend.services.email_service import send_alert_digest_email, smtp_configured
    if not smtp_configured():
        return
    try:
        from database.db_users import get_all_users
    except ImportError:
        from backend.database.db_users import get_all_users
    for user in get_all_users():
        email = (user or {}).get("email")
        if not email or str(user.get("status") or "active").lower() != "active":
            continue
        try:
            send_alert_digest_email(email, user.get("name") or "there", alerts)
        except Exception:
            logger.exception("Alert digest email failed for %s", email)


def refresh_risk_alerts() -> dict:
    """Raise alerts from live flood, earthquake and wildfire risk.

    Duplicates are skipped for ``RISK_ALERT_WINDOW_HOURS`` and all new alerts
    are sent as one digest email to every user address in the database. Only one
    refresh runs at a time so parallel triggers cannot create duplicates.
    """
    if not _risk_refresh_run.acquire(blocking=False):
        return {"new_alerts": 0, "alerts": [], "skipped": "refresh already running"}
    try:
        return _refresh_risk_alerts_locked()
    finally:
        _risk_refresh_run.release()


def _refresh_risk_alerts_locked() -> dict:
    new_alerts = []
    try:
        from services.flood_lstm_service import overview

        for city in overview(limit=50, live=True).get("cities", []):
            level = str(city.get("risk_level") or "").lower()
            if level not in {"high", "extreme"}:
                continue
            name = str(city.get("city") or "")
            alert = _raise_alert("flood", f"Elevated flood risk in {name} ({level})", level, name)
            if alert:
                new_alerts.append(alert)
    except Exception:
        logger.exception("Could not refresh flood alerts")

    try:
        from services.usgs_earthquake_service import fetch_usgs_events

        # Pakistan only: bounding box plus a place check so events located in
        # neighbouring countries are not reported.
        for event in fetch_usgs_events(
            minmagnitude=4.5,
            minlatitude=23.5,
            maxlatitude=37.5,
            minlongitude=60.5,
            maxlongitude=77.5,
            limit=50,
        ).get("events", []):
            place = event.get("place") or "Pakistan region"
            if "pakistan" not in place.lower():
                continue
            magnitude = float(event.get("magnitude") or 0)
            severity = "high" if magnitude >= 5.5 else "moderate"
            alert = _raise_alert("earthquake", f"M{magnitude:.1f} earthquake: {place}", severity, place)
            if alert:
                new_alerts.append(alert)
    except Exception:
        logger.exception("Could not refresh earthquake alerts")

    try:
        from services.wildfire_satellite import fetch_active_fire_events

        for event in fetch_active_fire_events(limit=20, days=7).get("events", []):
            title = str(event.get("title") or "Wildfire event")
            alert = _raise_alert("wildfire", f"Wildfire detected: {title}", "high", title)
            if alert:
                new_alerts.append(alert)
    except Exception:
        logger.exception("Could not refresh wildfire alerts")

    if new_alerts:
        threading.Thread(target=_email_alert_digest, args=(new_alerts,), daemon=True).start()
    logger.info("Risk alerts refreshed: %s new", len(new_alerts))
    return {"new_alerts": len(new_alerts), "alerts": new_alerts}


def _run_risk_refresh() -> None:
    global _LAST_RISK_REFRESH
    try:
        refresh_risk_alerts()
    except Exception:
        logger.exception("Risk alert refresh failed")
        with _risk_refresh_lock:
            _LAST_RISK_REFRESH = 0.0


def schedule_risk_refresh() -> bool:
    """Kick off a background risk-alert refresh at most once per interval."""
    global _LAST_RISK_REFRESH
    now = time.time()
    with _risk_refresh_lock:
        if now - _LAST_RISK_REFRESH < RISK_REFRESH_SECONDS:
            return False
        _LAST_RISK_REFRESH = now
    threading.Thread(target=_run_risk_refresh, daemon=True).start()
    return True


_LAST_ALERT_SEED = 0.0
ALERT_SEED_INTERVAL_SECONDS = 3600


def seed_alerts_from_live_data() -> None:
    """Populate the alerts table once from real USGS/flood data when it is empty."""
    global _LAST_ALERT_SEED
    now = time.time()
    if now - _LAST_ALERT_SEED < ALERT_SEED_INTERVAL_SECONDS:
        return
    _LAST_ALERT_SEED = now

    with get_db_connection() as conn:
        if not conn:
            return
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS n FROM alerts")
            row = cursor.fetchone()
            count = int(row["n"] if not USE_SQLITE else row[0])
            if count > 0:
                return
        except Exception:
            return
        finally:
            cursor.close()

    try:
        from services.usgs_earthquake_service import fetch_usgs_events

        quakes = fetch_usgs_events(minmagnitude=4.0, limit=5)
        for event in quakes.get("events", []):
            magnitude = float(event.get("magnitude") or 0)
            severity = "high" if magnitude >= 5.5 else "moderate"
            create_alert(
                "earthquake",
                f"M{magnitude:.1f} earthquake: {event.get('place') or 'Unknown location'}",
                severity,
                event.get("place") or "Pakistan region",
            )
    except Exception:
        logger.exception("Could not seed earthquake alerts")

    try:
        from services.flood_lstm_service import overview

        cities = overview(limit=50).get("cities", [])
        for city in cities:
            if str(city.get("risk_level") or "").lower() in {"high", "extreme"}:
                create_alert(
                    "flood",
                    f"Elevated flood risk in {city.get('city')} ({city.get('risk_level')})",
                    str(city.get("risk_level") or "moderate").lower(),
                    str(city.get("city") or ""),
                )
    except Exception:
        logger.exception("Could not seed flood alerts")


def mark_alert_read(alert_id: int, user_id: int) -> bool:
    with get_db_connection() as conn:
        if not conn:
            return False
        try:
            cursor = conn.cursor()
            p = _ph(None)
            cursor.execute(
                f"""UPDATE alerts SET is_read = {1 if USE_SQLITE else 'TRUE'}
                    WHERE id = {p} AND (user_id = {p} OR user_id IS NULL)""",
                (alert_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0
        except Exception:
            logger.exception("Failed to mark alert read")
            return False
        finally:
            cursor.close()


def mark_all_alerts_read(user_id: int) -> int:
    with get_db_connection() as conn:
        if not conn:
            return 0
        try:
            cursor = conn.cursor()
            p = _ph(None)
            cursor.execute(
                f"""UPDATE alerts SET is_read = {1 if USE_SQLITE else 'TRUE'}
                    WHERE is_read = {0 if USE_SQLITE else 'FALSE'}
                      AND (user_id = {p} OR user_id IS NULL)""",
                (user_id,),
            )
            conn.commit()
            return cursor.rowcount
        except Exception:
            logger.exception("Failed to mark all alerts read")
            return 0
        finally:
            cursor.close()


# ---------------------------------------------------------------------------
# User prediction history
# ---------------------------------------------------------------------------

def get_user_history(user_id: int, limit: int = 50):
    with get_db_connection() as conn:
        if not conn:
            return []
        try:
            cursor = conn.cursor()
            p = _ph(None)
            cursor.execute(
                f"""SELECT id, 'earthquake' AS type, COALESCE(model, 'earthquake') AS model,
                           location, risk_level, probability, prediction_date AS event_date,
                           created_at AS occurred_at
                    FROM predictions WHERE user_id = {p}
                    ORDER BY created_at DESC LIMIT {_ph(limit)}""",
                (user_id, limit),
            )
            quakes = _rows(cursor)

            cursor.execute(
                f"""SELECT id, 'flood' AS type, 'flood_lstm' AS model,
                           city AS location, risk_level, probability,
                           observation_date AS event_date,
                           prediction_timestamp AS occurred_at
                    FROM flood_lstm_predictions WHERE user_id = {p}
                    ORDER BY prediction_timestamp DESC LIMIT {_ph(limit)}""",
                (user_id, limit),
            )
            floods = _rows(cursor)

            combined = []
            for row in quakes:
                combined.append(
                    {
                        "id": row["id"],
                        "type": "earthquake",
                        "model": row["model"],
                        "location": row["location"],
                        "risk_level": row["risk_level"],
                        "probability": int(row["probability"] or 0),
                        "event_date": str(row["event_date"]) if row["event_date"] else None,
                        "occurred_at": str(row["occurred_at"]) if row["occurred_at"] else None,
                    }
                )
            for row in floods:
                probability = row["probability"]
                combined.append(
                    {
                        "id": row["id"],
                        "type": "flood",
                        "model": row["model"],
                        "location": row["location"],
                        "risk_level": row["risk_level"],
                        "probability": int(round(float(probability or 0) * 100)),
                        "event_date": str(row["event_date"]) if row["event_date"] else None,
                        "occurred_at": str(row["occurred_at"]) if row["occurred_at"] else None,
                    }
                )
            combined.sort(key=lambda item: item["occurred_at"] or "", reverse=True)
            return combined[:limit]
        except Exception:
            logger.exception("Failed to load prediction history")
            return []
        finally:
            cursor.close()


# ---------------------------------------------------------------------------
# Admin dashboard, audit log and configuration
# ---------------------------------------------------------------------------

def get_admin_metrics():
    with get_db_connection() as conn:
        if not conn:
            return {}
        try:
            cursor = conn.cursor()
            metrics = {}
            queries = {
                "users_total": "SELECT COUNT(*) AS n FROM users",
                "users_active": "SELECT COUNT(*) AS n FROM users WHERE status = 'active'",
                "users_pending": "SELECT COUNT(*) AS n FROM users WHERE status = 'pending'",
                "admins": "SELECT COUNT(*) AS n FROM users WHERE role = 'admin'",
                "moderators": "SELECT COUNT(*) AS n FROM users WHERE role = 'moderator'",
                "earthquake_predictions": "SELECT COUNT(*) AS n FROM predictions",
                "flood_predictions": "SELECT COUNT(*) AS n FROM flood_lstm_predictions",
                "alerts_total": "SELECT COUNT(*) AS n FROM alerts",
                "unread_alerts": "SELECT COUNT(*) AS n FROM alerts WHERE is_read = %s" % (0 if USE_SQLITE else "FALSE"),
                "audit_events": "SELECT COUNT(*) AS n FROM audit_logs",
            }
            for key, query in queries.items():
                cursor.execute(query)
                row = cursor.fetchone()
                metrics[key] = int(row["n"] if not USE_SQLITE else row["n"])

            cursor.execute(
                "SELECT id, name, email, role, status, created_at FROM users ORDER BY created_at DESC LIMIT 5"
            )
            metrics["recent_users"] = _rows(cursor)
            return metrics
        except Exception:
            logger.exception("Failed to load admin metrics")
            return {}
        finally:
            cursor.close()


def log_action(user: dict, action: str, details: str = "", ip_address: Optional[str] = None) -> bool:
    with get_db_connection() as conn:
        if not conn:
            return False
        try:
            cursor = conn.cursor()
            p = _ph(None)
            cursor.execute(
                f"""INSERT INTO audit_logs (user_id, user_email, action, details, ip_address)
                    VALUES ({p}, {p}, {p}, {p}, {p})""",
                (
                    user.get("id"),
                    user.get("email"),
                    action,
                    details,
                    ip_address,
                ),
            )
            conn.commit()
            return True
        except Exception:
            logger.exception("Failed to write audit log")
            return False
        finally:
            cursor.close()


def get_audit_logs(limit: int = 50, action: Optional[str] = None):
    with get_db_connection() as conn:
        if not conn:
            return []
        try:
            cursor = conn.cursor()
            if action:
                cursor.execute(
                    f"SELECT * FROM audit_logs WHERE action = {_ph(None)} ORDER BY created_at DESC LIMIT {_ph(limit)}",
                    (action, limit),
                )
            else:
                cursor.execute(
                    f"SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT {_ph(limit)}",
                    (limit,),
                )
            return _rows(cursor)
        except Exception:
            logger.exception("Failed to load audit logs")
            return []
        finally:
            cursor.close()


def get_config() -> dict:
    config = dict(DEFAULT_CONFIG)
    with get_db_connection() as conn:
        if not conn:
            return config
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT key, value FROM app_config")
            for row in cursor.fetchall():
                key = row["key"] if not USE_SQLITE else row["key"]
                value = row["value"] if not USE_SQLITE else row["value"]
                if key in CONFIG_KEYS:
                    try:
                        config[key] = json.loads(value)
                    except (TypeError, ValueError):
                        config[key] = value
            return config
        except Exception:
            logger.exception("Failed to load app config")
            return config
        finally:
            cursor.close()


def save_config(values: dict) -> dict:
    updates = {k: v for k, v in values.items() if k in CONFIG_KEYS}
    with get_db_connection() as conn:
        if not conn:
            return {}
        try:
            cursor = conn.cursor()
            for key, value in updates.items():
                p = _ph(None)
                if USE_SQLITE:
                    cursor.execute(
                        """INSERT INTO app_config (key, value, updated_at)
                           VALUES (?, ?, CURRENT_TIMESTAMP)
                           ON CONFLICT(key) DO UPDATE SET
                             value = excluded.value, updated_at = CURRENT_TIMESTAMP""",
                        (key, json.dumps(value)),
                    )
                else:
                    cursor.execute(
                        """INSERT INTO app_config (key, value, updated_at)
                           VALUES (%s, %s, NOW())
                           ON CONFLICT (key) DO UPDATE SET
                             value = EXCLUDED.value, updated_at = NOW()""",
                        (key, json.dumps(value)),
                    )
            conn.commit()
        except Exception:
            logger.exception("Failed to save app config")
        finally:
            cursor.close()
    return get_config()


# ---------------------------------------------------------------------------
# Moderators
# ---------------------------------------------------------------------------

def get_moderators():
    with get_db_connection() as conn:
        if not conn:
            return []
        try:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT id, name, email, status, created_at, last_active
                   FROM users WHERE role = 'moderator' ORDER BY created_at DESC"""
            )
            return _rows(cursor)
        except Exception:
            logger.exception("Failed to load moderators")
            return []
        finally:
            cursor.close()


def add_moderator(email: str) -> bool:
    with get_db_connection() as conn:
        if not conn:
            return False
        try:
            cursor = conn.cursor()
            p = _ph(None)
            cursor.execute(
                f"UPDATE users SET role = 'moderator' WHERE email = {p}",
                (email,),
            )
            conn.commit()
            return cursor.rowcount > 0
        except Exception:
            logger.exception("Failed to add moderator")
            return False
        finally:
            cursor.close()


def remove_moderator(user_id: int) -> bool:
    with get_db_connection() as conn:
        if not conn:
            return False
        try:
            cursor = conn.cursor()
            p = _ph(None)
            cursor.execute(
                f"UPDATE users SET role = 'user' WHERE id = {p} AND role = 'moderator'",
                (user_id,),
            )
            conn.commit()
            return cursor.rowcount > 0
        except Exception:
            logger.exception("Failed to remove moderator")
            return False
        finally:
            cursor.close()
