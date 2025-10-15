"""Lightweight SQLite helper utilities for the Real Estate MCP server."""

from __future__ import annotations

import logging
import sqlite3
import threading
from typing import Any, Mapping, Sequence

logger = logging.getLogger(__name__)

_connection_lock = threading.RLock()
_connection: sqlite3.Connection | None = None


def init(db_path: str) -> sqlite3.Connection:
    """Initialise the shared SQLite connection for the application."""
    global _connection
    with _connection_lock:
        if _connection is not None:
            return _connection

        logger.info("Opening SQLite database at %s", db_path)
        conn = sqlite3.connect(db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        _connection = conn
        return conn


def get_connection() -> sqlite3.Connection:
    """Return the active SQLite connection."""
    if _connection is None:
        raise RuntimeError("Database connection has not been initialised.")
    return _connection


def read_helper(query: str, params: Sequence[Any] | Mapping[str, Any] | None = None) -> list[sqlite3.Row]:
    """Execute a parameterised SELECT query and return all rows."""
    conn = get_connection()
    try:
        cursor = conn.execute(query, params or [])
        rows = cursor.fetchall()
        cursor.close()
        return rows
    except sqlite3.DatabaseError:
        logger.exception("Read query failed: %s", query)
        raise


def write_helper(query: str, params: Sequence[Any] | Mapping[str, Any] | None = None) -> dict[str, int | None]:
    """Execute an INSERT/UPDATE/DELETE query and return metadata."""
    conn = get_connection()
    try:
        cursor = conn.execute(query, params or [])
        conn.commit()
        info = {"rowcount": cursor.rowcount, "lastrowid": cursor.lastrowid}
        cursor.close()
        return info
    except sqlite3.DatabaseError:
        logger.exception("Write query failed: %s", query)
        conn.rollback()
        raise


def close() -> None:
    """Close the shared SQLite connection."""
    global _connection
    with _connection_lock:
        if _connection is not None:
            logger.info("Closing SQLite database connection")
            _connection.close()
            _connection = None

