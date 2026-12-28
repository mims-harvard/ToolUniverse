"""
SQLite-backed persistent cache for ToolUniverse.

The cache stores serialized tool results with TTL and version metadata.
Designed to be a drop-in persistent layer behind the in-memory cache.
"""

from __future__ import annotations

import logging
import os
import pickle
import shlex
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import Any, Dict, Iterator, Optional, Tuple

from ..utils import open_to_everybody, owned_by_another_user, taken_by_another_user

logger = logging.getLogger(__name__)

INDEX = "idx_cache_last_accessed"
BUSY_TIMEOUT = 30  # seconds to wait for another process that is writing
CHECK_EVERY_WRITES = 200  # how often a writer looks at the size of the file
MAX_REWRITE_BYTES = 1024**3  # rewriting takes about 8 s for this; other writers wait
SAVE_USES_EVERY = 60  # seconds between two updates of the times of last use
MAX_UNSAVED_USES = 2000  # or this many entries used since the last one
STEP_BYTES = 16 * 1024 * 1024  # deleted at once while trimming, about 20 ms
MIN_LOG_BYTES = 16 * 1024 * 1024  # size of the write-ahead log that nobody minds


def _sqlite_temp_folder() -> str:
    """Where sqlite puts the temporary file of a VACUUM."""
    if os.name == "nt":
        return tempfile.gettempdir()
    named = (os.environ.get("SQLITE_TMPDIR"), os.environ.get("TMPDIR"))
    for folder in (*named, "/var/tmp", "/usr/tmp", "/tmp"):
        if folder and os.path.isdir(folder) and os.access(folder, os.W_OK | os.X_OK):
            return folder
    return "."


class UntrustedCacheFile(PermissionError):
    """Somebody else could have written the entries, and reading them runs code."""


def _trusted_path(path: str) -> str:
    """``path`` without links; raises if another user can have written the cache there.

    The files beside it count too: sqlite takes over what a log holds. So does the
    folder: where everybody can replace files, a log can come and go between two
    looks at it.
    """
    if not hasattr(os, "geteuid"):  # Windows has no such owners and modes
        return path
    path = os.path.abspath(path)
    real = os.path.realpath(path)
    files = [real + ending for ending in ("", "-wal", "-shm", "-journal")]
    problem = None
    taken = taken_by_another_user(os.path.dirname(path))
    above = [taken] if taken else []
    for name in (*above, os.path.dirname(path), os.path.dirname(real), path, *files):
        with suppress(FileNotFoundError):
            if owned_by_another_user(name):
                problem = (
                    f"{name} belongs to user {os.stat(name).st_uid}, and this process "
                    f"runs as user {os.geteuid()}"
                )
            elif name in files and os.stat(name).st_mode & stat.S_IWOTH:
                problem = f"everybody can write to {name}"
        if problem:
            break
    else:
        folder = open_to_everybody(os.path.dirname(path)) or open_to_everybody(
            os.path.dirname(real)
        )
        if not folder:
            return real
        problem = (
            f"everybody can replace the files in {folder} "
            f"(`chmod o-w {shlex.quote(folder)}` changes that)"
        )
    raise UntrustedCacheFile(
        f"{problem}. A cache entry can run code when it is read, so nobody else may "
        "be able to write one. Set TOOLUNIVERSE_CACHE_PATH to a file in a folder of "
        "your own"
    )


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
    """SQLite-backed cache layer with TTL support.

    Writes and maintenance go through one connection, guarded by ``_lock``, reads
    through another, guarded by ``_read_lock``: so a read never waits for a write.
    ``_state_lock`` guards the noted uses and ``_in_maintenance``. Whoever needs
    several of these locks takes them in this order.
    """

    def __init__(self, path: str, *, enable: bool = True, max_bytes: int = 0):
        """``max_bytes`` limits the size of the file; 0 means no limit."""
        self.enabled = enable
        self.path = path
        self.max_bytes = max(0, max_bytes)
        # Set by the manager: writes happen in a thread that may take its time.
        self.background = False
        self.save_reads_at_once = False
        self._uses: Dict[str, Tuple[float, int]] = {}  # key: (last use, uses)
        self._uses_saved_at = time.time()
        self._writes_unchecked = CHECK_EVERY_WRITES  # the first store checks
        self._bytes_unchecked = 0
        self._trimming = False
        self._stopping = False
        self._in_maintenance = False
        self._lock = threading.RLock()
        self._read_lock = threading.RLock()
        # Reentrant like the others: a destructor may run in the thread that forks
        self._state_lock = threading.RLock()
        self._open_conn: Optional[sqlite3.Connection] = None
        self._open_read_conn: Optional[sqlite3.Connection] = None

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

    @property
    def _read_conn(self) -> sqlite3.Connection:
        """The connection for reads; the same rules, with ``_read_lock``."""
        if self._open_read_conn is None:
            self._open_read_conn = self._connect()
        return self._open_read_conn

    def _connect(self) -> sqlite3.Connection:
        path = _trusted_path(self.path)
        with suppress(OSError):  # there already, or sqlite says what is wrong
            # For this user only, also where the process's umask is open to everybody
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        connection = sqlite3.connect(
            path,  # the one that was checked: a link in between can change meanwhile
            timeout=BUSY_TIMEOUT,
            check_same_thread=False,
            isolation_level=None,  # autocommit
        )
        try:
            # Once more after the files are open: one could have appeared meanwhile
            connection.execute("PRAGMA schema_version").fetchone()
            _trusted_path(self.path)
        except BaseException:
            connection.close()
            raise
        return connection

    def _init_storage(self):
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, mode=0o700, exist_ok=True)
        self._open_conn = self._connect()
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._ensure_schema()
        try:
            with self._busy_timeout(0):
                self.cleanup_expired()
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc):  # locked: another process is writing
                raise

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

    def stop_maintenance(self):
        """Begin no step that can take seconds, and give up one that is running."""
        self._stopping = True
        with self._state_lock:
            if self._in_maintenance:
                self._open_conn.interrupt()

    def _acquire_from_maintenance(self):
        """Take _lock, giving up a long step that holds it.

        sqlite ignores an interrupt that comes just before the statement starts to
        run, so one call is not enough.
        """
        self.stop_maintenance()
        while not self._lock.acquire(timeout=0.05):
            self.stop_maintenance()

    def close(self):
        self._acquire_from_maintenance()
        try:
            with self._read_lock:
                if self.enabled and self._open_conn is not None:
                    self._save_uses()
                self.enabled = False
                self._disconnect()
        finally:
            self._lock.release()

    def close_if_free(self):
        """Close now, or leave it to the last user if another thread has the lock."""
        if self._lock.acquire(blocking=False):
            try:
                self.close()
            finally:
                self._lock.release()

    def _disconnect(self):
        conn, self._open_conn = self._open_conn, None
        read_conn, self._open_read_conn = self._open_read_conn, None
        for connection in (conn, read_conn):
            if connection is not None:
                connection.close()

    def before_fork(self):
        """No connection may cross a fork, so each side opens its own afterwards."""
        stopping = self._stopping
        self._acquire_from_maintenance()
        self._read_lock.acquire()
        self._stopping = stopping
        try:
            if self._open_conn is not None:
                self._save_uses()
                self._uses.clear()  # if not saved: both sides would count them
            self._disconnect()
        except sqlite3.Error:
            pass  # the locks are held all the same, and after_fork() releases them
        self._state_lock.acquire()

    def after_fork(self):
        self._state_lock.release()
        self._read_lock.release()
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
        with self._read_lock:
            if not self.enabled:
                return None
            row = self._read_conn.execute(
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

        self.note_use(cache_key)
        if self.save_reads_at_once:
            self._try_to_save_uses()
        return entry

    def note_use(self, cache_key: str):
        """Remember that an answer was used, from this file or from memory.

        The times are written together, once a minute: a use neither writes nor
        waits for another process. A killed process loses its last minute.
        """
        if not self.enabled:
            return
        now = time.time()
        with self._state_lock:
            uses = self._uses
            uses[cache_key] = (now, uses.get(cache_key, (0, 0))[1] + 1)
            due = (
                now - self._uses_saved_at > SAVE_USES_EVERY
                or len(uses) >= MAX_UNSAVED_USES
            )
        if due:
            self._try_to_save_uses()

    def _try_to_save_uses(self):
        """Save them unless a write or a trim holds the lock: that saves them too."""
        if self._lock.acquire(blocking=False):
            try:
                if self.enabled:
                    self._save_uses()
            finally:
                self._lock.release()

    # The methods from here to set() need _lock held.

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
    def _busy_timeout(self, seconds: float):
        """Wait only this long, instead of BUSY_TIMEOUT, if another process writes."""
        self._conn.execute(f"PRAGMA busy_timeout = {int(seconds * 1000)}")
        try:
            yield
        finally:
            self._conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT * 1000}")

    def _save_uses(self):
        """Write the noted uses, or keep them for the next time if the file is busy."""
        with self._state_lock:
            uses, self._uses = self._uses, {}
            self._uses_saved_at = time.time()
        if not uses:
            return
        try:
            with self._busy_timeout(0), self._transaction():
                self._conn.executemany(
                    """
                    UPDATE cache_entries
                    SET last_accessed = MAX(last_accessed, ?), hit_count = hit_count + ?
                    WHERE cache_key = ?
                    """,
                    [(when, count, key) for key, (when, count) in uses.items()],
                )
        except sqlite3.Error as exc:
            logger.debug("Times of cache uses not written yet: %s", exc)
            with self._state_lock:
                if len(uses) < MAX_UNSAVED_USES:
                    self._uses = {**uses, **self._uses}

    def _execute_long(self, statement: str) -> bool:
        """Run a statement that can take seconds, unless stop_maintenance() was called."""
        with self._state_lock:
            self._in_maintenance = True
        try:
            if self._stopping:
                return False
            self._conn.execute(statement)
            return True
        finally:
            with self._state_lock:
                self._in_maintenance = False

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

    def _release_space(self) -> bool:
        """Give free pages back to the disk; skipped if the file is busy."""
        try:
            # VACUUM writes the entries to a temporary file, the log and the file.
            needed = 3 * self._used_bytes()
            folders = (os.path.dirname(self.path) or ".", _sqlite_temp_folder())
            if any(shutil.disk_usage(folder).free < needed for folder in folders):
                return False
            with self._busy_timeout(0):
                rewritten = self._execute_long("VACUUM")
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            return rewritten
        except (OSError, sqlite3.Error) as exc:
            logger.debug("Space of the cache file not released: %s", exc)
            return False

    def _shorten_log(self):
        """Empty the write-ahead log, which grows while several processes write."""
        try:
            size = os.path.getsize(self.path + "-wal")
        except OSError:
            return
        if size <= max(MIN_LOG_BYTES, self.max_bytes // 4):
            return
        # It needs a moment in which nobody writes. sqlite's own waiting sleeps up
        # to 0.1 s between two tries, and then hardly ever meets one.
        give_up = time.monotonic() + 0.25
        with self._busy_timeout(0):
            while time.monotonic() < give_up:
                busy, _, _ = self._conn.execute(
                    "PRAGMA wal_checkpoint(TRUNCATE)"
                ).fetchone()
                if not busy:
                    return
                time.sleep(0.0005)

    def _trim(self, stored_bytes: int):
        """One step towards the limit, if the file is over it. Never raises.

        Expired entries go first, then those unused for longest, until the file is
        a tenth below the limit. One step for each store: so no store and no
        close() waits for all of it, and the next process carries on.
        """
        try:
            if not self._trimming:
                self._shorten_log()
                if self._used_bytes() > self.max_bytes:
                    self.cleanup_expired()
                    self._trimming = self._has_index() or self._execute_long(
                        f"CREATE INDEX IF NOT EXISTS {INDEX} ON cache_entries(last_accessed)"
                    )
            if self._trimming:
                self._save_uses()
                self._trimming = self._delete_oldest(max(STEP_BYTES, 2 * stored_bytes))
            if not self._trimming and self.background and self._file_is_oversized():
                self.background = self._release_space()  # else not in this process
        except Exception as exc:
            self._trimming = False
            logger.debug("Persistent cache not trimmed: %s", exc)

    def _has_index(self) -> bool:
        """The index is made at the first trim: most files never need it."""
        query = "SELECT 1 FROM sqlite_master WHERE name = ?"
        return self._conn.execute(query, (INDEX,)).fetchone() is not None

    def _delete_oldest(self, most_bytes: int) -> bool:
        """Delete one batch; False when the file is far enough below the limit."""
        target = self.max_bytes * 9 // 10
        with self._transaction():  # the size cannot change until the end of it
            left = min(self._used_bytes() - target, most_bytes)
            batch = []
            for rowid, size in self._conn.execute(
                "SELECT rowid, LENGTH(value) FROM cache_entries"
                " ORDER BY last_accessed LIMIT 1000"
            ).fetchall():
                if left <= 0:
                    break
                batch.append((rowid,))
                left -= size
            self._conn.executemany("DELETE FROM cache_entries WHERE rowid = ?", batch)
            return bool(batch) and self._used_bytes() > target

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
        if self.max_bytes and len(payload) > self.max_bytes // 2:
            self.delete(cache_key)  # it would push out most of the others
            return
        with self._lock:
            if not self.enabled:
                return
            # Use provided timestamps if available, otherwise calculate them
            if created_at is None:
                created_at = time.time()
            if expires_at is None and ttl is not None:
                expires_at = created_at + ttl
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
                    created_at,  # not the time now: the writer may be behind
                    expires_at,
                ),
            )
            with self._state_lock:
                if self._uses.get(cache_key, (created_at, 0))[0] < created_at:
                    del self._uses[cache_key]  # uses of the answer it replaced

            if not self.max_bytes:
                return
            self._writes_unchecked += 1
            self._bytes_unchecked += len(payload)
            if (
                self._trimming
                or self._writes_unchecked >= CHECK_EVERY_WRITES
                or self._bytes_unchecked * 20 >= self.max_bytes
            ):
                self._writes_unchecked = self._bytes_unchecked = 0
                self._trim(len(payload))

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
            self._save_uses()
        with self._read_lock:
            if not self.enabled:
                return iter([])
            if namespace:
                cur = self._read_conn.execute(
                    """
                    SELECT cache_key, namespace, version, value, ttl,
                           created_at, last_accessed, expires_at, hit_count
                    FROM cache_entries WHERE namespace = ?
                    """,
                    (namespace,),
                )
            else:
                cur = self._read_conn.execute(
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
        with self._read_lock:
            if not self.enabled:
                return {"enabled": False}
            cur = self._read_conn.execute(
                "SELECT COUNT(*), SUM(LENGTH(value)) FROM cache_entries"
            )
            count, total_bytes = cur.fetchone()
            return {
                "enabled": True,
                "entries": count or 0,
                "approx_bytes": total_bytes or 0,
                "path": self.path,
            }
