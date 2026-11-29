"""
Per-user key/value store backed by SQLite.

Persistent, cross-service access to per-user data (preferences, saved
locations, etc.). Any part of the app can read/write via the UserStore
instance held on Ircawp (reachable from plugins as backend.parent.user_store).

Keys are namespaced strings owned by the calling feature, e.g.
"globals.location" or "img.style", so each feature can own its prefix.

Thread safety: every operation opens its own short-lived connection, so no
connections are shared between threads and no locking is needed. Overhead is
negligible at this project's scale (handful of users, few keys).
"""

import os
import sqlite3
from typing import List, Optional


class UserStore:
    """SQLite-backed per-user key/value store."""

    def __init__(self, db_path: str, console=None):
        """
        Initialize the store, creating the parent dir and table if needed.

        Args:
            db_path: Path to the SQLite database file
            console: Optional Rich console for logging
        """
        self.db_path = db_path
        self.console = console

        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)

        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_kv (
                    user_id    TEXT NOT NULL,
                    key        TEXT NOT NULL,
                    value      TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY (user_id, key)
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

        if console:
            console.log(f"[black on blue]UserStore ready: {db_path}")

    def _connect(self) -> sqlite3.Connection:
        """Open a short-lived connection. Callers own commit + close (see each method)."""
        return sqlite3.connect(self.db_path, timeout=5)

    def get(self, user_id: str, key: str, default: Optional[str] = None) -> Optional[str]:
        """
        Get a stored value.

        Args:
            user_id: Stable user identifier (e.g. Slack user ID)
            key: Namespaced key (e.g. "globals.location")
            default: Value to return if no row exists

        Returns:
            The stored value, or `default` if the key is not set
        """
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT value FROM user_kv WHERE user_id = ? AND key = ?",
                (user_id, key),
            ).fetchone()
            return row[0] if row else default
        finally:
            conn.close()

    def set(self, user_id: str, key: str, value: str) -> None:
        """
        Set (upsert) a value for a user.

        Args:
            user_id: Stable user identifier
            key: Namespaced key
            value: String value to store
        """
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO user_kv (user_id, key, value)
                VALUES (?, ?, ?)
                ON CONFLICT (user_id, key)
                DO UPDATE SET value = excluded.value,
                             updated_at = datetime('now')
                """,
                (user_id, key, value),
            )
            conn.commit()
        finally:
            conn.close()

    def delete(self, user_id: str, key: str) -> bool:
        """
        Delete a key for a user.

        Args:
            user_id: Stable user identifier
            key: Namespaced key

        Returns:
            True if a row was removed, False if the key was not set
        """
        conn = self._connect()
        try:
            cursor = conn.execute(
                "DELETE FROM user_kv WHERE user_id = ? AND key = ?",
                (user_id, key),
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def keys(self, user_id: str) -> List[str]:
        """
        List all keys stored for a user.

        Args:
            user_id: Stable user identifier

        Returns:
            List of key strings (may be empty)
        """
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT key FROM user_kv WHERE user_id = ? ORDER BY key",
                (user_id,),
            ).fetchall()
            return [row[0] for row in rows]
        finally:
            conn.close()
