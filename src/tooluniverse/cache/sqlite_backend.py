"""
SQLite-backed persistent cache for ToolUniverse.

The cache stores serialized tool results with TTL and version metadata.
Designed to be a drop-in persistent layer behind the in-memory cache.
"""

from __future__ import annotations

import os
import pickle
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterator, Optional


@dataclass
class CacheEntry:
    key: str
    payload: bytes  # the pickled answer
    namespace: str
    version: str
    ttl: Optional[int]
    created_at: float
    last_accessed: float
    hit_count: int
    expires_at: Optional[float] = None  # Store expires_at from database

    @property
    def value(self) -> Any:
        return pickle.loads(self.payload)


class PersistentCache:
    """SQLite-backed cache layer with TTL support."""

    def __init__(self, path: str, *, enable: bool = True):
        self.enabled = enable
        self.path = path
        self._lock = threading.RLock()
        self._open_conn: Optional[sqlite3.Connection] = None

        if self.enabled:
            self._init_storage()

    @property
    def _conn(self) -> sqlite3.Connection:
        """The connection, opened again after a fork.

        Use it with the lock held and ``enabled`` checked under that lock: closing
        it under a running query crashes the interpreter.
        """
        if self._open_conn is None:
            self._init_storage()
        return self._open_conn

    def _init_storage(self):
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._open_conn = sqlite3.connect(
            self.path,
            timeout=30,
            check_same_thread=False,
            isolation_level=None,  # autocommit
        )
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._ensure_schema()
        self.cleanup_expired()

    def _ensure_schema(self):
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cache_entries (
                cache_key TEXT PRIMARY KEY,
                namespace TEXT NOT NULL,
                version TEXT,
                value BLOB NOT NULL,
                ttl INTEGER,
                created_at REAL NOT NULL,
                last_accessed REAL NOT NULL,
                expires_at REAL,
                hit_count INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cache_namespace ON cache_entries(namespace)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cache_expires ON cache_entries(expires_at)"
        )

    def close(self):
        with self._lock:
            self.enabled = False
            self._disconnect()

    def close_if_free(self):
        """Close now, or leave it to the last user if another thread has the lock."""
        if self._lock.acquire(blocking=False):
            try:
                self.close()
            finally:
                self._lock.release()

    def _disconnect(self):
        conn, self._open_conn = self._open_conn, None
        if conn is not None:
            conn.close()

    def before_fork(self):
        """No connection may cross a fork, so each side opens its own afterwards."""
        self._lock.acquire()
        try:
            self._disconnect()
        except sqlite3.Error:
            pass  # the lock is held all the same, and after_fork() releases it

    def after_fork(self):
        self._lock.release()

    def cleanup_expired(self):
        with self._lock:
            if not self.enabled:
                return
            now = time.time()
            self._conn.execute(
                "DELETE FROM cache_entries WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (now,),
            )

    def get(self, cache_key: str) -> Optional[CacheEntry]:
        with self._lock:
            if not self.enabled:
                return None
            row = self._conn.execute(
                """
                SELECT cache_key, namespace, version, value, ttl, created_at,
                       last_accessed, expires_at, hit_count
                FROM cache_entries WHERE cache_key = ?
                """,
                (cache_key,),
            ).fetchone()
            if not row:
                return None

            expires_at = row[7]
            if expires_at is not None and expires_at <= time.time():
                self._conn.execute(
                    "DELETE FROM cache_entries WHERE cache_key = ?", (cache_key,)
                )
                return None

            entry = CacheEntry(
                key=row[0],
                namespace=row[1],
                version=row[2] or "",
                payload=row[3],
                ttl=row[4],
                created_at=row[5],
                last_accessed=row[6],
                hit_count=row[8],
                expires_at=row[7],  # Store expires_at from database
            )

            self._conn.execute(
                """
                UPDATE cache_entries
                SET last_accessed = ?, hit_count = hit_count + 1
                WHERE cache_key = ?
                """,
                (time.time(), cache_key),
            )
            return entry

    def set(
        self,
        cache_key: str,
        payload: bytes,
        *,
        namespace: str,
        version: str,
        ttl: Optional[int],
        created_at: Optional[float] = None,
        expires_at: Optional[float] = None,
    ):
        with self._lock:
            if not self.enabled:
                return
            # Use provided timestamps if available, otherwise calculate them
            if created_at is None:
                created_at = time.time()
            if expires_at is None and ttl is not None:
                expires_at = created_at + ttl
            now = time.time()
            self._conn.execute(
                """
                INSERT INTO cache_entries(cache_key, namespace, version, value, ttl,
                                          created_at, last_accessed, expires_at, hit_count)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(cache_key) DO UPDATE SET
                    namespace=excluded.namespace,
                    version=excluded.version,
                    value=excluded.value,
                    ttl=excluded.ttl,
                    created_at=excluded.created_at,
                    last_accessed=excluded.last_accessed,
                    expires_at=excluded.expires_at,
                    hit_count=excluded.hit_count
                """,
                (
                    cache_key,
                    namespace,
                    version,
                    payload,
                    ttl,
                    created_at,
                    now,
                    expires_at,
                ),
            )

    def delete(self, cache_key: str):
        with self._lock:
            if not self.enabled:
                return
            self._conn.execute(
                "DELETE FROM cache_entries WHERE cache_key = ?", (cache_key,)
            )

    def clear(self, namespace: Optional[str] = None):
        with self._lock:
            if not self.enabled:
                return
            if namespace:
                self._conn.execute(
                    "DELETE FROM cache_entries WHERE namespace = ?", (namespace,)
                )
            else:
                self._conn.execute("DELETE FROM cache_entries")

    def iter_entries(self, namespace: Optional[str] = None) -> Iterator[CacheEntry]:
        with self._lock:
            if not self.enabled:
                return iter([])
            if namespace:
                cur = self._conn.execute(
                    """
                    SELECT cache_key, namespace, version, value, ttl,
                           created_at, last_accessed, expires_at, hit_count
                    FROM cache_entries WHERE namespace = ?
                    """,
                    (namespace,),
                )
            else:
                cur = self._conn.execute(
                    """
                    SELECT cache_key, namespace, version, value, ttl,
                           created_at, last_accessed, expires_at, hit_count
                    FROM cache_entries
                    """
                )
            rows = cur.fetchall()

        for row in rows:
            yield CacheEntry(
                key=row[0],
                namespace=row[1],
                version=row[2] or "",
                payload=row[3],
                ttl=row[4],
                created_at=row[5],
                last_accessed=row[6],
                hit_count=row[8],
                expires_at=row[7],
            )

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            if not self.enabled:
                return {"enabled": False}
            cur = self._conn.execute(
                "SELECT COUNT(*), SUM(LENGTH(value)) FROM cache_entries"
            )
            count, total_bytes = cur.fetchone()
            return {
                "enabled": True,
                "entries": count or 0,
                "approx_bytes": total_bytes or 0,
                "path": self.path,
            }
