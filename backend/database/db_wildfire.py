"""Database helpers for Wildfire CNN prediction history.

Uses the project's shared database configuration when it is reachable
(SQLite via ``USE_SQLITE=true`` or PostgreSQL when ``psycopg2`` and a server
are available). Otherwise predictions are stored in a small local SQLite file
so the analysis history works out of the box without any database setup.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from database.db_config import get_db_connection, USE_SQLITE

LOCAL_DB_PATH = Path(__file__).resolve().parent / "wildfire_predictions.db"


@contextmanager
def _local_connection():
    path = Path(os.getenv("WILDFIRE_SQLITE_PATH") or str(LOCAL_DB_PATH)).expanduser()
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def _connection():
    """Yield ``(connection, is_sqlite)``; falls back to local SQLite."""
    if USE_SQLITE:
        with get_db_connection() as conn:
            yield conn, True
        return

    try:
        import psycopg2  # noqa: F401
    except ImportError:
        psycopg2_available = False
    else:
        psycopg2_available = True

    if psycopg2_available:
        with get_db_connection() as conn:
            if conn is not None:
                yield conn, False
                return

    with _local_connection() as conn:
        yield conn, True


def _ensure_table(cursor, is_sqlite: bool) -> None:
    if is_sqlite:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS wildfire_predictions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT,
                model_version TEXT,
                probability REAL,
                predicted INTEGER,
                risk_level TEXT,
                threshold REAL,
                image_width INTEGER,
                image_height INTEGER,
                prediction_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                input_metadata TEXT
            )
            """
        )
    else:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS wildfire_predictions (
                id SERIAL PRIMARY KEY,
                filename VARCHAR(255),
                model_version VARCHAR(50),
                probability DOUBLE PRECISION,
                predicted INTEGER,
                risk_level VARCHAR(50),
                threshold DOUBLE PRECISION,
                image_width INTEGER,
                image_height INTEGER,
                prediction_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                input_metadata TEXT
            )
            """
        )


def save_wildfire_prediction(result: dict, filename: Optional[str] = None) -> bool:
    if os.getenv("WILDFIRE_STORE_PREDICTIONS", "true").lower() not in {"1", "true", "yes"}:
        return False
    try:
        prediction = result.get("prediction", {})
        image = result.get("input", {})
        model = result.get("model", {})
        metadata = json.dumps(
            {
                "label": prediction.get("label"),
                "confidence": prediction.get("confidence"),
                "content_type": image.get("content_type"),
                "resized_to": image.get("resized_to"),
                "satellite": image.get("satellite"),
            }
        )
        values = (
            (filename or image.get("filename") or "uploaded_image")[:255],
            model.get("version"),
            prediction.get("post_fire_probability"),
            int(bool(prediction.get("burn_scar_detected"))),
            prediction.get("risk_level"),
            prediction.get("threshold_used"),
            image.get("width"),
            image.get("height"),
            metadata,
        )
        with _connection() as (conn, is_sqlite):
            if conn is None:
                return False
            cursor = conn.cursor()
            _ensure_table(cursor, is_sqlite)
            if is_sqlite:
                cursor.execute(
                    """
                    INSERT INTO wildfire_predictions
                    (filename, model_version, probability, predicted, risk_level,
                     threshold, image_width, image_height, input_metadata)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    values,
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO wildfire_predictions
                    (filename, model_version, probability, predicted, risk_level,
                     threshold, image_width, image_height, input_metadata)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    values,
                )
            conn.commit()
        return True
    except Exception:
        return False


def list_wildfire_predictions(limit: int = 20) -> list[dict]:
    limit = max(1, min(int(limit), 100))
    try:
        with _connection() as (conn, is_sqlite):
            if conn is None:
                return []
            cursor = conn.cursor()
            _ensure_table(cursor, is_sqlite)
            if is_sqlite:
                cursor.execute(
                    """
                    SELECT id, filename, model_version, probability, predicted,
                           risk_level, threshold, image_width, image_height,
                           prediction_timestamp, input_metadata
                    FROM wildfire_predictions
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, filename, model_version, probability, predicted,
                           risk_level, threshold, image_width, image_height,
                           prediction_timestamp, input_metadata
                    FROM wildfire_predictions
                    ORDER BY id DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
            rows = cursor.fetchall()
    except Exception:
        return []

    records = []
    for row in rows:
        item = dict(row)
        metadata = {}
        raw_metadata = item.get("input_metadata")
        if raw_metadata:
            try:
                metadata = json.loads(raw_metadata)
            except (TypeError, json.JSONDecodeError):
                metadata = {}
        timestamp = item.get("prediction_timestamp")
        if isinstance(timestamp, datetime):
            timestamp = timestamp.replace(tzinfo=timestamp.tzinfo or timezone.utc).isoformat()
        elif timestamp is not None:
            timestamp = str(timestamp)
        records.append(
            {
                "id": item.get("id"),
                "filename": item.get("filename"),
                "model_version": item.get("model_version"),
                "probability": item.get("probability"),
                "predicted": bool(item.get("predicted")),
                "risk_level": item.get("risk_level"),
                "threshold": item.get("threshold"),
                "width": item.get("image_width"),
                "height": item.get("image_height"),
                "timestamp": timestamp,
                "label": metadata.get("label"),
                "confidence": metadata.get("confidence"),
                "satellite": metadata.get("satellite") or {},
            }
        )
    return records
