"""
Database Configuration Module
Centralized database configuration for DisasterGuard
Uses PostgreSQL by default for production, with SQLite as an opt-in local dev option.

All required tables are created automatically on application startup via
``initialize_database()`` so a fresh checkout works without manual SQL steps.
"""

import logging
import os
import sqlite3
from contextlib import contextmanager

from dotenv import load_dotenv

logger = logging.getLogger("disasterguard.database")

# Path is now ../../.env since we're in database/ directory
load_dotenv(os.path.join(os.path.dirname(__file__), '..', '..', '.env'))

# Production default is PostgreSQL; set USE_SQLITE=true only for local dev.
USE_SQLITE = os.getenv("USE_SQLITE", "false").strip().lower() in {"1", "true", "yes", "on"}

# SQLite database file path
SQLITE_DB_PATH = os.path.join(os.path.dirname(__file__), '..', 'disasterguard.db')

# PostgreSQL Database Configuration (if USE_SQLITE is False)
DB_CONFIG = {
    'host': os.getenv('DB_HOST', 'localhost'),
    'port': int(os.getenv('DB_PORT', '5432')),
    'database': os.getenv('DB_NAME', 'disasterguard'),
    'user': os.getenv('DB_USER', 'postgres'),
    'password': os.getenv('DB_PASSWORD', '')
}

# Single source of truth for the schema. Keep these in sync with the dedicated
# helpers (db_earthquake.py / db_flood_lstm.py), which also use IF NOT EXISTS.
_SCHEMA_SQLITE = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name VARCHAR(100) NOT NULL,
        email VARCHAR(100) UNIQUE NOT NULL,
        password VARCHAR(255),
        role VARCHAR(20) DEFAULT 'user',
        phone VARCHAR(20),
        location VARCHAR(255),
        ip_address VARCHAR(50),
        provider VARCHAR(20) DEFAULT 'local',
        provider_id VARCHAR(100),
        profile_picture TEXT,
        status VARCHAR(20) DEFAULT 'active',
        two_factor_enabled INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        type VARCHAR(100),
        message TEXT,
        severity VARCHAR(50),
        location VARCHAR(255),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        is_read INTEGER DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS predictions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        model TEXT DEFAULT 'earthquake',
        location TEXT,
        risk_level TEXT,
        probability INTEGER,
        prediction_date DATE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS flood_lstm_predictions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        city TEXT NOT NULL,
        latitude REAL,
        longitude REAL,
        model_version TEXT,
        probability REAL,
        predicted INTEGER,
        risk_level TEXT,
        threshold REAL,
        observation_date DATE,
        prediction_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        input_metadata TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS auth_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email VARCHAR(100) NOT NULL,
        purpose VARCHAR(20) NOT NULL,
        token VARCHAR(255) NOT NULL UNIQUE,
        expires_at VARCHAR(50) NOT NULL,
        used INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS app_config (
        key VARCHAR(100) PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        user_email VARCHAR(100),
        action VARCHAR(100) NOT NULL,
        details TEXT,
        ip_address VARCHAR(50),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS chat_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        session_id VARCHAR(128),
        role VARCHAR(16) NOT NULL,
        content TEXT NOT NULL,
        city VARCHAR(128),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_user_id ON chat_messages (user_id)",
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_session_id ON chat_messages (session_id)",
]

_SCHEMA_POSTGRES = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        name VARCHAR(100) NOT NULL,
        email VARCHAR(100) UNIQUE NOT NULL,
        password VARCHAR(255),
        role VARCHAR(20) DEFAULT 'user',
        phone VARCHAR(20),
        location VARCHAR(255),
        ip_address VARCHAR(50),
        provider VARCHAR(20) DEFAULT 'local',
        provider_id VARCHAR(100),
        profile_picture TEXT,
        status VARCHAR(20) DEFAULT 'active',
        two_factor_enabled BOOLEAN DEFAULT FALSE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS alerts (
        id SERIAL PRIMARY KEY,
        user_id INTEGER REFERENCES users(id),
        type VARCHAR(100),
        message TEXT,
        severity VARCHAR(50),
        location VARCHAR(255),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        is_read BOOLEAN DEFAULT FALSE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS predictions (
        id SERIAL PRIMARY KEY,
        user_id INTEGER REFERENCES users(id),
        model VARCHAR(50) DEFAULT 'earthquake',
        location VARCHAR(255),
        risk_level VARCHAR(50),
        probability INTEGER,
        prediction_date DATE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS flood_lstm_predictions (
        id SERIAL PRIMARY KEY,
        user_id INTEGER REFERENCES users(id),
        city VARCHAR(255) NOT NULL,
        latitude DOUBLE PRECISION,
        longitude DOUBLE PRECISION,
        model_version VARCHAR(50),
        probability DOUBLE PRECISION,
        predicted INTEGER,
        risk_level VARCHAR(50),
        threshold DOUBLE PRECISION,
        observation_date DATE,
        prediction_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        input_metadata TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS auth_tokens (
        id SERIAL PRIMARY KEY,
        email VARCHAR(100) NOT NULL,
        purpose VARCHAR(20) NOT NULL,
        token VARCHAR(255) NOT NULL UNIQUE,
        expires_at VARCHAR(50) NOT NULL,
        used BOOLEAN DEFAULT FALSE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS app_config (
        key VARCHAR(100) PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_logs (
        id SERIAL PRIMARY KEY,
        user_id INTEGER,
        user_email VARCHAR(100),
        action VARCHAR(100) NOT NULL,
        details TEXT,
        ip_address VARCHAR(50),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS chat_messages (
        id SERIAL PRIMARY KEY,
        user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        session_id VARCHAR(128),
        role VARCHAR(20) NOT NULL,
        content TEXT NOT NULL,
        city VARCHAR(128),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_user_id ON chat_messages (user_id)",
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_session_id ON chat_messages (session_id)",
]


# Columns added after the first production deployment. Existing databases are
# upgraded in place so a restart never requires a manual migration step.
_REQUIRED_COLUMNS = {
    "users": {"two_factor_enabled": "BOOLEAN DEFAULT FALSE" if not USE_SQLITE else "INTEGER DEFAULT 0"},
    "predictions": {"user_id": "INTEGER", "model": "VARCHAR(50) DEFAULT 'earthquake'" if not USE_SQLITE else "TEXT DEFAULT 'earthquake'"},
    "flood_lstm_predictions": {"user_id": "INTEGER"},
}


def _table_columns(cursor, table: str) -> set:
    if USE_SQLITE:
        cursor.execute(f"PRAGMA table_info({table})")
        return {row[1] for row in cursor.fetchall()}
    cursor.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
        (table,),
    )
    return {row["column_name"] for row in cursor.fetchall()}


def _ensure_columns(cursor) -> None:
    """Add newer columns to databases created by older releases."""
    for table, columns in _REQUIRED_COLUMNS.items():
        try:
            existing = _table_columns(cursor, table)
        except Exception:
            logger.exception("Could not inspect columns for %s", table)
            continue
        for column, definition in columns.items():
            if column not in existing:
                try:
                    cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                    logger.info("Added column %s.%s", table, column)
                except Exception:
                    logger.exception("Could not add column %s.%s", table, column)


def initialize_database() -> bool:
    """Create every required table if it does not exist yet.

    Safe to call on every application start. Returns False (with a log entry)
    when the database cannot be reached.
    """
    statements = _SCHEMA_SQLITE if USE_SQLITE else _SCHEMA_POSTGRES
    try:
        with get_db_connection() as conn:
            if not conn:
                logger.error("Database initialization skipped: no connection")
                return False
            cursor = conn.cursor()
            for statement in statements:
                cursor.execute(statement)
            _ensure_columns(cursor)
            conn.commit()
            cursor.close()
            logger.info("Database initialized (%s)", "SQLite" if USE_SQLITE else "PostgreSQL")
            return True
    except Exception:
        logger.exception("Database initialization failed")
        return False


@contextmanager
def get_db_connection():
    """Get database connection - uses SQLite by default"""
    conn = None
    try:
        if USE_SQLITE:
            conn = sqlite3.connect(SQLITE_DB_PATH)
            conn.row_factory = sqlite3.Row  # To get dictionaries from rows
            yield conn
        else:
            import psycopg2
            from psycopg2.extras import RealDictCursor
            conn = psycopg2.connect(**DB_CONFIG)
            conn.cursor_factory = RealDictCursor  # Return dictionaries for PostgreSQL
            yield conn
    except ImportError as e:
        if not USE_SQLITE:
            logger.error("psycopg2 not installed. Run: pip install psycopg2-binary")
            yield None
        else:
            raise
    except Exception:
        logger.exception("Database connection error")
        yield None
    finally:
        if conn:
            conn.close()


def get_connection_string():
    """Get database connection string for SQLAlchemy or other tools"""
    if USE_SQLITE:
        return f"sqlite:///{SQLITE_DB_PATH}"
    return f"postgresql://{DB_CONFIG['user']}:{DB_CONFIG['password']}@{DB_CONFIG['host']}:{DB_CONFIG['port']}/{DB_CONFIG['database']}"


def test_connection():
    """Test if database connection is working properly"""
    try:
        with get_db_connection() as conn:
            if conn:
                # Test a simple query
                cursor = conn.cursor()
                cursor.execute("SELECT 1")
                cursor.close()
                return {"success": True, "message": f"Database connection established successfully! ({'SQLite' if USE_SQLITE else 'PostgreSQL'})"}
            return {"success": False, "message": "Could not connect to database"}
    except Exception as e:
        return {"success": False, "message": f"Database connection error: {str(e)}"}
