"""
Result cache manager that coordinates in-memory and persistent storage.
"""

from __future__ import annotations

import atexit
import logging
import os
import pickle
import queue
import threading
import time
import weakref
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Optional, Sequence

from .memory_cache import LRUCache, SingleFlight
from .sqlite_backend import CacheEntry, PersistentCache, UntrustedCacheFile

logger = logging.getLogger(__name__)

DEFAULT_MAX_BYTES = 1024**3  # of the file on disk


def _max_bytes_from_env() -> int:
    text = os.environ.get("TOOLUNIVERSE_CACHE_MAX_BYTES", "").strip()
    try:
        return int(text) if text else DEFAULT_MAX_BYTES
    except ValueError:
        logger.warning(
            "TOOLUNIVERSE_CACHE_MAX_BYTES must be a whole number of bytes, not %r;"
            " using %d",
            text,
            DEFAULT_MAX_BYTES,
        )
        return DEFAULT_MAX_BYTES


# Global registry for cleanup on exit
_active_cache_managers: weakref.WeakSet["ResultCacheManager"] = weakref.WeakSet()


def _cleanup_all_cache_managers():
    """Cleanup all active cache managers on Python exit."""
    for manager in list(_active_cache_managers):
        try:
            manager.close()
        except Exception:
            pass


# Register cleanup function to run on Python exit
atexit.register(_cleanup_all_cache_managers)

_CLOSE_FILE = object()  # stop sign for a writer that nobody waits for

_fork_lock = threading.Lock()
_managers_at_fork: List["ResultCacheManager"] = []
_caches_at_fork: List[PersistentCache] = []


def _before_fork():
    _fork_lock.acquire()
    for manager in list(_active_cache_managers):
        _managers_at_fork.append(manager)
        persistent = manager.persistent
        if persistent is not None:
            persistent.before_fork()
            _caches_at_fork.append(persistent)


def _after_fork():
    while _caches_at_fork:
        _caches_at_fork.pop().after_fork()
    _managers_at_fork.clear()
    _fork_lock.release()


def _after_fork_in_child():
    for manager in _managers_at_fork:
        manager._forget_other_threads()
    _after_fork()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(
        before=_before_fork,
        after_in_parent=_after_fork,
        after_in_child=_after_fork_in_child,
    )


@dataclass
class CacheRecord:
    """One answer in memory, pickled so that every reader gets a copy of its own."""

    payload: Optional[bytes]
    expires_at: Optional[float]
    namespace: str
    version: str
    value: Any = None  # the answer itself, only if it cannot be pickled (payload None)


class ResultCacheManager:
    """Facade around memory + persistent cache layers."""

    def __init__(
        self,
        *,
        memory_size: int = 256,
        memory_bytes: int = 64 * 1024 * 1024,
        persistent_path: Optional[str] = None,
        persistent_bytes: Optional[int] = None,
        enabled: bool = True,
        persistence_enabled: bool = True,
        singleflight: bool = True,
        default_ttl: Optional[int] = None,
        async_persist: Optional[bool] = None,
        async_queue_size: int = 10000,
        warn_on_persistence_error: bool = True,
    ):
        """``persistent_bytes`` limits the file on disk, 0 for no limit. Without it
        TOOLUNIVERSE_CACHE_MAX_BYTES counts, and then DEFAULT_MAX_BYTES."""
        self.enabled = enabled
        self.default_ttl = default_ttl

        self.memory = LRUCache(max_size=memory_size, max_bytes=memory_bytes)
        persistence_path = persistent_path
        if persistence_path is None:
            cache_dir = os.environ.get("TOOLUNIVERSE_CACHE_DIR")
            if cache_dir:
                persistence_path = os.path.join(cache_dir, "tooluniverse_cache.sqlite")
        self.persistent = None
        if persistence_enabled and persistence_path:
            # No shell expands "~" in the JSON settings of an MCP client
            persistence_path = os.path.expanduser(persistence_path)
            try:
                if persistent_bytes is None:
                    persistent_bytes = _max_bytes_from_env()
                self.persistent = PersistentCache(
                    persistence_path, enable=True, max_bytes=persistent_bytes
                )
            except Exception as exc:
                warn = warn_on_persistence_error or isinstance(exc, UntrustedCacheFile)
                log = logger.warning if warn else logger.debug
                log("Failed to initialize persistent cache; using memory only: %s", exc)
                self.persistent = None

        self.singleflight = SingleFlight() if singleflight else None
        self._init_async_persistence(async_persist, async_queue_size)

        # Register this instance for cleanup on exit
        _active_cache_managers.add(self)

    # ------------------------------------------------------------------
    # Helper methods
    # ------------------------------------------------------------------
    @staticmethod
    def compose_key(namespace: str, version: str, cache_key: str) -> str:
        return f"{namespace}::{version}::{cache_key}"

    def _now(self) -> float:
        return time.time()

    def _ttl_or_default(self, ttl: Optional[int]) -> Optional[int]:
        return ttl if ttl is not None else self.default_ttl

    def _init_async_persistence(
        self, async_persist: Optional[bool], async_queue_size: int
    ) -> None:
        if async_persist is None:
            async_persist = os.getenv(
                "TOOLUNIVERSE_CACHE_ASYNC_PERSIST", "true"
            ).lower() in ("true", "1", "yes")

        self.async_persist = bool(
            async_persist and self.persistent is not None and self.enabled
        )
        if self.persistent:
            self.persistent.background = self.async_persist
        self._queue_limit = max(1, async_queue_size)
        self._reset_writer()

    def _reset_writer(self) -> None:
        # Holds stores (dict), flush() markers (Event) and the stop signs (None and
        # _CLOSE_FILE).
        # SimpleQueue, because close() may run from a destructor.
        self._queue: "queue.SimpleQueue[Any]" = queue.SimpleQueue()
        # Reentrant, because the garbage collector can run the destructor of the
        # ToolUniverse that owned this cache while this thread is inside close().
        self._writer_lock = threading.RLock()
        self._worker_thread: Optional[threading.Thread] = None  # from the first store

    def _forget_other_threads(self) -> None:
        """In a forked child: the writer and the callers of other threads are gone.

        What was queued is written by the parent. The child writes its own stores
        directly: a multiprocessing child ends without the clean-up at exit.
        """
        self.async_persist = False
        self._reset_writer()
        if self.persistent:
            self.persistent.background = False
            self.persistent.save_reads_at_once = True  # for the same reason
        self.memory.renew_lock()
        if self.singleflight:
            self.singleflight = SingleFlight()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def get(self, *, namespace: str, version: str, cache_key: str) -> Optional[Any]:
        if not self.enabled:
            return None

        composed = self.compose_key(namespace, version, cache_key)
        record = self.memory.get(composed)
        if record and record.expires_at and record.expires_at <= self._now():
            self.memory.delete(composed)
            record = None
        if not record:
            entry = self._get_from_persistent(composed)
            if not entry:
                return None
            if not isinstance(entry.payload, bytes):
                # Not written by this package: ask the tool again.
                logger.warning("Cached answer of %s is unreadable", namespace)
                return None
            record = CacheRecord(
                payload=entry.payload,
                expires_at=entry.expires_at,
                namespace=namespace,
                version=version,
            )
            self.memory.set(composed, record, size=len(entry.payload))
        elif persistent := self.persistent:
            persistent.note_use(composed)

        if record.payload is None:
            return record.value
        try:
            return pickle.loads(record.payload)
        except Exception as exc:
            # A class that is gone or cannot be rebuilt: ask the tool again.
            logger.warning("Cached answer of %s is unreadable: %s", namespace, exc)
            return None

    def set(
        self,
        *,
        namespace: str,
        version: str,
        cache_key: str,
        value: Any,
        ttl: Optional[int] = None,
    ):
        if not self.enabled:
            return

        effective_ttl = self._ttl_or_default(ttl)
        expires_at = self._now() + effective_ttl if effective_ttl else None
        composed = self.compose_key(namespace, version, cache_key)
        try:
            payload = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
        except Exception as exc:
            logger.warning(
                "Answer of %s cannot be pickled; cached in memory only: %s",
                namespace,
                exc,
            )
            payload = None

        self.memory.set(
            composed,
            CacheRecord(
                payload=payload,
                expires_at=expires_at,
                namespace=namespace,
                version=version,
                value=value if payload is None else None,
            ),
            size=len(payload or b""),
        )

        if self.persistent and payload is not None:
            job = {
                "cache_key": composed,
                "payload": payload,
                "namespace": namespace,
                "version": version,
                "ttl": effective_ttl,
                "created_at": self._now(),
                "expires_at": expires_at,
            }
            if not self._schedule_persist(job):
                self._persist(job)

    def delete(self, *, namespace: str, version: str, cache_key: str):
        composed = self.compose_key(namespace, version, cache_key)
        self.memory.delete(composed)
        if self.persistent:
            try:
                self.persistent.delete(composed)
            except Exception as exc:
                logger.warning("Persistent cache delete failed: %s", exc)

    def clear(self, namespace: Optional[str] = None):
        if namespace:
            # Clear matching namespace in memory
            keys_to_remove = [
                key
                for key, record in self.memory.items()
                if hasattr(record, "namespace") and record.namespace == namespace
            ]
            for key in keys_to_remove:
                self.memory.delete(key)
        else:
            self.memory.clear()

        if self.persistent:
            try:
                self.flush()
                self.persistent.clear(namespace=namespace)
            except Exception as exc:
                logger.warning("Persistent cache clear failed: %s", exc)

    def bulk_get(self, requests: Sequence[Dict[str, str]]) -> Dict[str, Any]:
        """Fetch multiple cache entries at once.

        Args:
            requests: Iterable of dicts containing ``namespace``, ``version`` and ``cache_key``.

        Returns
            Mapping of composed cache keys to cached values.
        """

        if not self.enabled:
            return {}

        hits: Dict[str, Any] = {}
        for request in requests:
            namespace = request["namespace"]
            version = request["version"]
            cache_key = request["cache_key"]
            value = self.get(
                namespace=namespace,
                version=version,
                cache_key=cache_key,
            )
            if value is not None:
                composed = self.compose_key(namespace, version, cache_key)
                hits[composed] = value

        return hits

    def stats(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "memory": self.memory.stats(),
            "persistent": (
                self.persistent.stats() if self.persistent else {"enabled": False}
            ),
            "async_persist": self.async_persist,
            "pending_writes": self._queue.qsize(),
        }

    def dump(self, namespace: Optional[str] = None) -> Iterator[Dict[str, Any]]:
        if not self.persistent:
            return iter([])
        self.flush()
        return self._readable_entries(namespace)

    def _readable_entries(self, namespace: Optional[str]) -> Iterator[Dict[str, Any]]:
        for entry in self._iter_persistent(namespace=namespace):
            try:
                value = entry.value
            except Exception as exc:
                logger.warning("Cached answer %s is unreadable: %s", entry.key, exc)
                continue
            yield {
                "cache_key": entry.key,
                "namespace": entry.namespace,
                "version": entry.version,
                "ttl": entry.ttl,
                "created_at": entry.created_at,
                "last_accessed": entry.last_accessed,
                "hit_count": entry.hit_count,
                "value": value,
            }

    def _get_from_persistent(self, composed_key: str) -> Optional[CacheEntry]:
        if not self.persistent:
            return None
        try:
            return self.persistent.get(composed_key)
        except Exception as exc:
            logger.warning("Persistent cache read failed: %s", exc)
            self.persistent = None
            return None

    def _iter_persistent(self, namespace: Optional[str]):
        if not self.persistent:
            return iter([])
        try:
            return self.persistent.iter_entries(namespace=namespace)
        except Exception as exc:
            logger.warning("Persistent cache iterator failed: %s", exc)
            return iter([])

    # ------------------------------------------------------------------
    # Context manager for singleflight
    # ------------------------------------------------------------------
    def singleflight_guard(self, composed_key: str):
        if self.singleflight:
            return self.singleflight.acquire(composed_key)
        return _DummyContext()

    def close(self):
        """Write what is queued, stop the writer and close the file."""
        with self._writer_lock:
            self.async_persist = False  # nothing is queued behind the stop sign
            worker = self._worker_thread
            if worker is not None:
                self._queue.put(None)
        if worker is threading.current_thread():
            # A destructor that happened to run in the writer: it cannot wait for
            # itself. It finishes the queue, and the file closes with the last user.
            return
        if worker is not None:
            worker.join(0.5)
            while worker.is_alive():  # it still writes what is queued
                if self.persistent:
                    self.persistent.stop_maintenance()
                worker.join(0.1)
        if self.persistent:
            try:
                self.persistent.close()
            except Exception as exc:
                logger.warning("Persistent cache close failed: %s", exc)

        # Remove from global registry
        _active_cache_managers.discard(self)

    def close_without_waiting(self):
        """close() for a destructor, which can run in any thread at any moment.

        That thread may hold the lock of another cache, or be the one that forks and
        holds them all; if it waited here, both sides could wait for ever. So the
        writer is only told to finish the queue and to close the file itself. At the
        end of the program _cleanup_all_cache_managers() still waits for it.
        """
        with self._writer_lock:
            self.async_persist = False
            worker = self._worker_thread
            if worker is not None:
                self._queue.put(_CLOSE_FILE)
                return
        if self.persistent:
            self.persistent.close_if_free()

    # ------------------------------------------------------------------
    # Async persistence helpers
    # ------------------------------------------------------------------

    def flush(self):
        """Wait until everything stored so far is on disk."""
        worker = self._worker_thread
        if worker is None or worker is threading.current_thread():
            return
        written = threading.Event()
        self._queue.put(written)
        # A writer that has stopped (closed meanwhile) never gets to the marker.
        while worker.is_alive() and not written.wait(timeout=1):
            pass

    def _schedule_persist(self, job: Dict[str, Any]) -> bool:
        """Queue a store for the writer; False if the caller has to write it."""
        with self._writer_lock:
            if not self.async_persist:
                return False
            if self._queue.qsize() >= self._queue_limit:
                logger.warning(
                    "Async cache queue full; falling back to synchronous persistence"
                )
                return False
            if self._worker_thread is None:
                worker = threading.Thread(
                    target=self._async_worker, name="ResultCacheWriter", daemon=True
                )
                try:
                    worker.start()
                except RuntimeError:  # the interpreter is exiting, or no thread left
                    return False
                self._worker_thread = worker
            self._queue.put(job)
            return True

    def _async_worker(self):
        while (job := self._queue.get()) is not None:
            if job is _CLOSE_FILE:
                if self.persistent:
                    self.persistent.close()
                return
            if isinstance(job, threading.Event):
                job.set()
            else:
                self._persist(job)

    def _persist(self, job: Dict[str, Any]) -> None:
        persistent = self.persistent
        if persistent is None:
            return
        try:
            persistent.set(**job)
        except Exception as exc:
            logger.warning("Persistent cache write failed; using memory only: %s", exc)
            self.persistent = None
            self.async_persist = False


class _DummyContext:
    def __enter__(self):
        return None

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False
