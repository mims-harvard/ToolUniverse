"""
SQLite-backed persistent cache for ToolUniverse.

The cache stores serialized tool results with TTL and version metadata.
Designed to be a drop-in persistent layer behind the in-memory cache.
"""

from __future__ import annotations

import logging
import os
import pickle
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Dict, Iterator, Optional, Tuple

logger = logging.getLogger(__name__)

BUSY_TIMEOUT = 30  # seconds to wait for another process that is writing
CHECK_EVERY_WRITES = 200  # how often a writer looks at the size of the file
MAX_REWRITE_BYTES = 1024**3  # rewriting takes about 8 s for this, and blocks writers
READS_PER_UPDATE = 100  # reads noted in memory before their times are written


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

    def __init__(self, path: str, *, enable: bool = True, max_bytes: int = 0):
        """``max_bytes`` limits the size of the file; 0 means no limit."""
        self.enabled = enable
        self.path = path
        self.max_bytes = max(0, max_bytes)
        self.reads_per_update = READS_PER_UPDATE
        self._reads: Dict[str, Tuple[float, int]] = {}  # key: (last read, reads)
        self._writes_unchecked = 0
        self._bytes_unchecked = 0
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
            timeout=BUSY_TIMEOUT,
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
            if self.enabled and self._open_conn is not None:
                self._save_reads()
            self.enabled = False
            self._disconnect()

    def _disconnect(self):
        conn, self._open_conn = self._open_conn, None
        if conn is not None:
            conn.close()

    def before_fork(self):
        """No connection may cross a fork, so each side opens its own afterwards."""
        self._lock.acquire()
        try:
            if self._open_conn is not None:
                self._save_reads()
                self._reads.clear()  # if not saved: both sides would count them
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

            self._reads[cache_key] = (
                time.time(),
                self._reads.get(cache_key, (0, 0))[1] + 1,
            )
            if len(self._reads) >= self.reads_per_update:
                self._save_reads()
            return entry

    # The methods below that start with an underscore need the lock held.

    @contextmanager
    def _transaction(self):
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._conn.execute("COMMIT")
        except BaseException:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise

    @contextmanager
    def _without_waiting(self):
        """Fail at once, instead of after BUSY_TIMEOUT, if another process writes."""
        self._conn.execute("PRAGMA busy_timeout = 0")
        try:
            yield
        finally:
            self._conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT * 1000}")

    def _save_reads(self):
        """Write the times of the noted reads, or keep them if the file is busy.

        In batches, so that a read neither writes nor waits for another process.
        """
        if not self._reads:
            return
        try:
            with self._without_waiting(), self._transaction():
                self._conn.executemany(
                    """
                    UPDATE cache_entries
                    SET last_accessed = MAX(last_accessed, ?), hit_count = hit_count + ?
                    WHERE cache_key = ?
                    """,
                    [(when, count, key) for key, (when, count) in self._reads.items()],
                )
        except sqlite3.Error as exc:
            logger.debug("Times of cache reads not written yet: %s", exc)
            if len(self._reads) < 100 * READS_PER_UPDATE:
                return
        self._reads.clear()

    def _pragma(self, name: str) -> int:
        return self._conn.execute(f"PRAGMA {name}").fetchone()[0]

    def _used_bytes(self) -> int:
        """Size of the file without the free pages that new entries will fill."""
        pages = self._pragma("page_count") - self._pragma("freelist_count")
        return pages * self._pragma("page_size")

    def _file_is_oversized(self) -> bool:
        """Free pages keep the file well above the limit, and rewriting it is quick."""
        size = self._pragma("page_count") * self._pragma("page_size")
        return size > 1.25 * self.max_bytes and self._used_bytes() <= MAX_REWRITE_BYTES

    def _release_space(self):
        """Give free pages back to the disk; skipped if the file is busy."""
        try:
            free = shutil.disk_usage(os.path.dirname(self.path) or ".").free
            if free < 2 * self._used_bytes():  # VACUUM writes the entries twice
                return
            with self._without_waiting():
                self._conn.execute("VACUUM")
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        except (OSError, sqlite3.Error) as exc:
            logger.debug("Space of the cache file not released: %s", exc)

    def over_limit(self) -> bool:
        with self._lock:
            if not self.enabled or not self.max_bytes:
                return False
            return self._used_bytes() > self.max_bytes or self._file_is_oversized()

    def trim(self):
        """If the file is over its limit, delete the entries unused for longest.

        Stops a tenth below the limit. Never raises: the next check tries again.
        The lock is free between the steps, so other threads can go on reading.
        """
        try:
            if not self.over_limit():
                return
            with self._lock:
                if not self.enabled:
                    return
                self._save_reads()
                # Made at the first trim: most files never need it, and it makes
                # each write a little slower.
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_cache_last_accessed"
                    " ON cache_entries(last_accessed)"
                )
            while self._delete_oldest():
                pass
            with self._lock:
                if self.enabled and self._file_is_oversized():
                    self._release_space()
        except Exception as exc:
            logger.debug("Persistent cache not trimmed: %s", exc)

    def _delete_oldest(self) -> bool:
        """Delete one batch (takes the lock itself); False when there is room again."""
        with self._lock:
            if not self.enabled:
                return False
            with self._transaction():  # the size cannot change until the end of it
                excess = self._used_bytes() - self._trim_target()
                if excess <= 0:
                    return False
                excess = min(excess, 16 * 1024 * 1024)  # keeps each step short
                batch = []
                for rowid, size in self._conn.execute(
                    "SELECT rowid, LENGTH(value) FROM cache_entries"
                    " ORDER BY last_accessed LIMIT 1000"
                ).fetchall():
                    if excess <= 0:
                        break
                    batch.append((rowid,))
                    excess -= size
                self._conn.executemany(
                    "DELETE FROM cache_entries WHERE rowid = ?", batch
                )
                return bool(batch)

    def _trim_target(self) -> int:
        return self.max_bytes * 9 // 10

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
        if self.max_bytes and len(payload) > self._trim_target():
            self.delete(cache_key)  # would push out everything, itself included
            return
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
            self._reads.pop(cache_key, None)  # reads of the answer it replaced

            self._writes_unchecked += 1
            self._bytes_unchecked += len(payload)
            check = self.max_bytes and (
                self._writes_unchecked >= CHECK_EVERY_WRITES
                or self._bytes_unchecked * 20 >= self.max_bytes
            )
            if check:
                self._writes_unchecked = self._bytes_unchecked = 0
        if check:
            self.trim()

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
                self._release_space()

    def iter_entries(self, namespace: Optional[str] = None) -> Iterator[CacheEntry]:
        with self._lock:
            if not self.enabled:
                return iter([])
            self._save_reads()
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
