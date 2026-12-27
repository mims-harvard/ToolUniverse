"""The result cache on disk: its size limit, least recently used first, and freed space."""

import multiprocessing
import os
import sqlite3
import threading
import time
from contextlib import closing

import pytest

from tooluniverse.cache import result_cache_manager, sqlite_backend
from tooluniverse.cache.result_cache_manager import ResultCacheManager
from tooluniverse.cache.sqlite_backend import PersistentCache

pytestmark = pytest.mark.unit

MB = 1024 * 1024


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "cache.sqlite")


def _put(cache, *keys, size=10_000):
    for key in keys:
        cache.set(key, b"x" * size, namespace="tool", version="v1", ttl=None)


def _keys(path):
    with closing(sqlite3.connect(path)) as conn:
        return {row[0] for row in conn.execute("SELECT cache_key FROM cache_entries")}


def _fill(path, count, size=10_000):
    """A file without a limit, as every version up to now wrote it."""
    with closing(PersistentCache(path)) as cache:
        _put(cache, *(f"old{number:05d}" for number in range(count)), size=size)


def _disk_bytes(path):
    return sum(
        os.path.getsize(path + end)
        for end in ("", "-wal")
        if os.path.exists(path + end)
    )


@pytest.fixture
def busy(path):
    """Call it to make another connection hold the file for writing."""
    other = sqlite3.connect(path, isolation_level=None)
    yield lambda: other.execute("BEGIN IMMEDIATE")
    other.close()


# --- clear() gives the space back -------------------------------------------


def test_clear_shrinks_the_file(path):
    manager = ResultCacheManager(persistent_path=path)
    for number in range(300):
        manager.set(namespace="t", version="v", cache_key=str(number), value="x" * 9000)
    manager.flush()
    assert _disk_bytes(path) > 2 * MB
    manager.clear()
    assert _disk_bytes(path) < 0.1 * MB
    manager.set(namespace="t", version="v", cache_key="new", value=1)
    manager.flush()
    assert [entry["value"] for entry in manager.dump()] == [1]
    manager.close()


def test_clear_works_while_another_process_reads(path):
    """The reader keeps what it was reading; the space comes back later at worst."""
    _fill(path, 50)
    with closing(sqlite3.connect(path)) as reader:
        rows = reader.execute("SELECT value FROM cache_entries")
        assert len(rows.fetchone()[0]) == 10_000
        with closing(PersistentCache(path)) as cache:
            cache.clear()
            assert cache.stats()["entries"] == 0
        assert len(rows.fetchall()) == 49


def test_space_is_not_released_while_another_process_writes(path, busy):
    """Skipped at once and without an error, and the other's work is kept."""
    _fill(path, 50)
    with closing(PersistentCache(path)) as cache:
        busy()
        start = time.monotonic()
        with cache._lock:
            cache._release_space()
        assert time.monotonic() - start < 5
        assert cache.stats()["entries"] == 50


# --- the limit --------------------------------------------------------------


def test_the_file_stays_under_the_limit(path):
    """The newest stay, the oldest go, and only as many as necessary."""
    with closing(PersistentCache(path, max_bytes=2 * MB)) as cache:
        for number in range(1000):  # 10 MB
            _put(cache, f"{number:04d}")
            assert cache._used_bytes() < 2.2 * MB
        kept = sorted(_keys(path))
        assert kept[-1] == "0999"
        assert kept == [f"{number:04d}" for number in range(1000 - len(kept), 1000)]
        assert len(kept) > 120
    assert os.path.getsize(path) < 2.5 * MB


def test_an_answer_read_lately_stays(path):
    with closing(PersistentCache(path, max_bytes=MB)) as cache:
        _put(cache, "used", "unused")
        for number in range(300):
            _put(cache, str(number))
            assert cache.get("used") is not None
    assert "used" in _keys(path)
    assert "unused" not in _keys(path)


def test_zero_means_no_limit(path):
    with closing(PersistentCache(path, max_bytes=0)) as cache:
        _put(cache, *map(str, range(500)))
        assert cache.stats()["entries"] == 500


@pytest.mark.parametrize("share", [0.6, 0.89, 2])
def test_an_answer_too_large_for_the_limit_pushes_out_nothing(path, share):
    with closing(PersistentCache(path, max_bytes=MB)) as cache:
        _put(cache, "small", "huge")
        _put(cache, "huge", size=int(share * MB))
        assert cache.get("huge") is None  # nor is the answer it replaced kept
        assert cache.get("small") is not None


def _store(manager, *keys, size=9000):
    for key in keys:
        manager.set(namespace="t", version="v", cache_key=key, value="x" * size)


def _is_cached(manager, key):
    return manager.get(namespace="t", version="v", cache_key=key) is not None


@pytest.mark.parametrize("writer", ["in time", "behind"])
def test_an_answer_served_from_memory_counts_as_used(path, writer):
    """It never reaches the file, so the file has to be told."""
    manager = ResultCacheManager(persistent_path=path, persistent_bytes=MB)
    _store(manager, "used", "unused")
    for number in range(300):
        _store(manager, str(number))
        assert _is_cached(manager, "used")
        if writer == "in time":
            manager.flush()
    manager.close()
    manager = ResultCacheManager(persistent_path=path, persistent_bytes=MB)
    assert _is_cached(manager, "used")
    assert not _is_cached(manager, "unused")
    manager.close()


def test_expired_answers_go_first(path):
    """Even if they are the newest."""
    with closing(PersistentCache(path, max_bytes=2 * MB)) as cache:
        _put(cache, *(f"good{number}" for number in range(80)))
        for number in range(80):
            cache.set(
                f"expired{number}",
                b"x" * 10_000,
                namespace="t",
                version="v",
                ttl=None,
                expires_at=time.time() + 0.2,
            )
        time.sleep(0.3)
        _put(cache, *(f"new{number}" for number in range(60)))
        assert len([key for key in _keys(path) if key.startswith("good")]) == 80


@pytest.mark.parametrize("async_persist", [True, False])
def test_an_old_file_over_the_limit_is_trimmed_by_stores(path, async_persist):
    """The writer thread also rewrites it, or it would keep its size for ever."""
    _fill(path, 500)
    assert os.path.getsize(path) > 4 * MB
    manager = ResultCacheManager(
        persistent_path=path, persistent_bytes=MB, async_persist=async_persist
    )
    _store(manager, "new")
    manager.flush()
    manager.close()
    kept = _keys(path)
    assert "t::v::new" in kept and "old00499" in kept and "old00000" not in kept
    assert 60 < len(kept) < 120
    assert (os.path.getsize(path) <= MB) == async_persist


@pytest.mark.parametrize("enabled", [True, False])
def test_opening_an_old_file_trims_nothing(path, enabled):
    """So a start never waits for it; nor does a cache that is switched off delete anything."""
    _fill(path, 500)
    manager = ResultCacheManager(
        persistent_path=path, persistent_bytes=MB, enabled=enabled
    )
    assert manager._worker_thread is None
    if not enabled:
        _store(manager, "new")
    manager.close()
    assert len(_keys(path)) == 500


def test_a_trim_goes_step_by_step(path, monkeypatch):
    """A store deletes a little, and the next process carries on."""
    _fill(path, 500)
    monkeypatch.setattr(sqlite_backend, "STEP_BYTES", 200_000)
    left = [500]
    for number in range(3):
        manager = ResultCacheManager(persistent_path=path, persistent_bytes=MB)
        _store(manager, f"new{number}")
        manager.close()
        left.append(len(_keys(path)))
    assert all(5 < a - b < 40 for a, b in zip(left, left[1:])), left


def _hold_vacuum(cache, monkeypatch):
    """Put a statement that runs for minutes in the place of VACUUM."""
    started = threading.Event()
    execute_long = cache._execute_long

    def slow(statement):
        if statement == "VACUUM":
            started.set()
            statement = (
                "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n)"
                " SELECT COUNT(*) FROM n WHERE i < 0 OR i > 5e9 LIMIT 1"
            )
        execute_long(statement)

    monkeypatch.setattr(cache, "_execute_long", slow)
    return started


@pytest.mark.parametrize("end", ["close", "fork"])
def test_nobody_waits_while_the_file_is_rewritten(path, monkeypatch, end):
    """Reads go on, and close() and a fork give the rewriting up."""
    if end == "fork" and not hasattr(os, "fork"):
        pytest.skip("needs fork")
    _fill(path, 500)
    manager = ResultCacheManager(persistent_path=path, persistent_bytes=MB)
    started = _hold_vacuum(manager.persistent, monkeypatch)
    _store(manager, "new")
    assert started.wait(30)
    start = time.monotonic()
    assert manager.persistent.get("old00499") is not None
    assert manager.stats()["persistent"]["entries"] > 60
    if end == "fork":
        child = os.fork()
        if not child:
            os._exit(0)
        os.waitpid(child, 0)
        _store(manager, "after")
    manager.close()
    assert time.monotonic() - start < 10
    assert manager.persistent is not None
    assert {"t::v::new", "old00499"} | (
        {"t::v::after"} if end == "fork" else set()
    ) <= _keys(path)


@pytest.mark.parametrize("end", ["close", "before_fork"])
def test_an_interrupt_that_comes_too_early_is_repeated(path, monkeypatch, end):
    """sqlite ignores one that arrives just before the statement starts to run."""

    class StartsLate:
        def __init__(self, connection):
            self._connection = connection

        def __getattr__(self, name):
            return getattr(self._connection, name)

        def execute(self, statement, *args):
            if statement.startswith("WITH RECURSIVE"):
                about_to_start.set()
                time.sleep(0.5)
            return self._connection.execute(statement, *args)

    about_to_start = threading.Event()
    _fill(path, 500)
    manager = ResultCacheManager(persistent_path=path, persistent_bytes=MB)
    cache = manager.persistent
    _hold_vacuum(cache, monkeypatch)
    cache._open_conn = StartsLate(cache._open_conn)
    _store(manager, "new")
    assert about_to_start.wait(30)
    start = time.monotonic()
    getattr(cache, end)()
    assert time.monotonic() - start < 10
    if end == "before_fork":
        cache.after_fork()
    manager.close()


def test_a_destructor_in_the_forking_thread_does_not_wait_for_itself(path):
    """The collector can close a cache between the two fork hooks."""
    cache = ResultCacheManager(persistent_path=path).persistent

    def fork_and_collect():
        cache.before_fork()
        cache.close()
        cache.after_fork()

    thread = threading.Thread(target=fork_and_collect, daemon=True)
    thread.start()
    thread.join(10)
    assert not thread.is_alive()


def test_the_file_is_not_rewritten_without_room(path, monkeypatch):
    """Neither beside the file nor in the folder for temporary files."""
    _fill(path, 200)
    usage = sqlite_backend.shutil.disk_usage(".")
    monkeypatch.setenv("SQLITE_TMPDIR", os.path.dirname(path))
    monkeypatch.setattr(
        sqlite_backend.shutil, "disk_usage", lambda folder: usage._replace(free=1000)
    )
    with closing(PersistentCache(path)) as cache, cache._lock:
        assert cache._release_space() is False
        monkeypatch.undo()
        assert cache._release_space() is True


def test_a_trim_that_fails_costs_nothing(path, busy, monkeypatch):
    """The entries stay, no error reaches the caller, and the cache goes on."""
    _fill(path, 200)
    monkeypatch.setattr(sqlite_backend, "BUSY_TIMEOUT", 0)
    with closing(PersistentCache(path, max_bytes=MB)) as cache:
        busy()
        with cache._lock:
            cache._trim(0)
        assert cache.stats()["entries"] == 200
        assert cache.get("old00000") is not None


def test_a_read_does_not_wait_for_a_writer(path, busy, monkeypatch):
    """Nor does opening the file."""
    monkeypatch.setattr(sqlite_backend, "MAX_UNSAVED_USES", 10)
    _fill(path, 25)
    busy()
    start = time.monotonic()
    with closing(PersistentCache(path)) as cache:
        for number in range(25):
            assert cache.get(f"old{number:05d}") is not None
    assert time.monotonic() - start < 5


def test_every_use_is_counted(path, monkeypatch):
    """Uses are written in batches, but the counts in the file come out right."""
    monkeypatch.setattr(sqlite_backend, "MAX_UNSAVED_USES", 100)
    with closing(PersistentCache(path)) as cache:
        _put(cache, *map(str, range(150)))
        for key in [*map(str, range(150)), "0"]:
            cache.get(key)
        counts = {entry.key: entry.hit_count for entry in cache.iter_entries()}
        assert counts == {**dict.fromkeys(map(str, range(150)), 1), "0": 2}
        cache.get("0")
        _put(cache, "0")  # a new answer starts from nothing
        assert {e.key: e.hit_count for e in cache.iter_entries()}["0"] == 0
        cache.get("1")
    with closing(PersistentCache(path)) as cache:
        assert {e.key: e.hit_count for e in cache.iter_entries()}["1"] == 2


def test_uses_are_written_once_a_minute(path, monkeypatch):
    with closing(PersistentCache(path)) as cache:
        _put(cache, "key")
        cache.get("key")
        cache.get("key")

        def count():
            with closing(sqlite3.connect(path)) as conn:
                return conn.execute("SELECT hit_count FROM cache_entries").fetchone()[0]

        assert count() == 0
        cache._uses_saved_at -= sqlite_backend.SAVE_USES_EVERY + 1
        cache.get("key")
        assert count() == 3


def test_threads_read_and_write_while_the_file_is_trimmed(path):
    manager = ResultCacheManager(
        persistent_path=path, persistent_bytes=MB, memory_size=1
    )
    wrong = []

    def work(name):
        for number in range(300):
            key = {"namespace": "t", "version": "v", "cache_key": f"{name}{number}"}
            manager.set(**key, value=[name, number, "x" * 9000])
            answer = manager.get(**key)
            if answer is not None and answer[:2] != [name, number]:
                wrong.append(answer)

    threads = [threading.Thread(target=work, args=(name,)) for name in "abcd"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert manager.persistent is not None
    manager.close()
    assert wrong == []
    assert _keys(path)
    assert os.path.getsize(path) < 1.5 * MB


def _write_many(path, name, failed):
    manager = ResultCacheManager(persistent_path=path, persistent_bytes=MB)
    for number in range(200):
        manager.set(
            namespace="t", version="v", cache_key=f"{name}{number}", value="x" * 9000
        )
    manager.flush()
    if manager.persistent is None:
        failed.set()
    manager.close()


@pytest.mark.parametrize("method", ["spawn", "fork"])
def test_processes_share_a_limited_file(path, method):
    if method not in multiprocessing.get_all_start_methods():
        pytest.skip(f"no {method} here")
    context = multiprocessing.get_context(method)
    failed = context.Event()
    parent = ResultCacheManager(persistent_path=path, persistent_bytes=MB)
    workers = [
        context.Process(target=_write_many, args=(path, name, failed)) for name in "abc"
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(60)
    parent.close()
    assert [worker.exitcode for worker in workers] == [0, 0, 0]
    assert not failed.is_set()
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert 50 < len(_keys(path)) < 130


def _read_and_leave(cache):
    cache.get(namespace="t", version="v", cache_key="k")
    os._exit(0)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
def test_reads_around_a_fork_are_counted_once(path):
    """A forked worker ends without a clean-up, so it writes its reads at once."""
    manager = ResultCacheManager(persistent_path=path)
    manager.set(namespace="t", version="v", cache_key="k", value=1)
    manager.flush()
    manager.memory.clear()
    manager.get(namespace="t", version="v", cache_key="k")
    manager.memory.clear()
    worker = multiprocessing.get_context("fork").Process(
        target=_read_and_leave, args=(manager,)
    )
    worker.start()
    worker.join(30)
    assert [entry["hit_count"] for entry in manager.dump()] == [2]
    manager.close()


def test_a_profile_without_changes_keeps_the_manager(path, monkeypatch):
    from tooluniverse import ToolUniverse

    monkeypatch.setenv("TOOLUNIVERSE_CACHE_PATH", path)
    tu = ToolUniverse(tool_files={}, keep_default_tools=False)
    manager = tu.cache_manager
    tu._apply_cache_config({"enabled": True, "memory_size": 256, "persist": True})
    tu._apply_cache_config({"ttl": 0})
    assert tu.cache_manager is manager
    tu._apply_cache_config({"ttl": 5})
    assert tu.cache_manager is not manager
    tu.close()


# --- the setting ------------------------------------------------------------


@pytest.mark.parametrize(
    "text, limit",
    [(None, 1024**3), ("", 1024**3), ("5000", 5000), ("0", 0), ("1GB", 1024**3)],
)
def test_the_limit_comes_from_the_environment(path, monkeypatch, text, limit):
    if text is None:
        monkeypatch.delenv("TOOLUNIVERSE_CACHE_MAX_BYTES", raising=False)
    else:
        monkeypatch.setenv("TOOLUNIVERSE_CACHE_MAX_BYTES", text)
    assert result_cache_manager._max_bytes_from_env() == limit
    manager = ResultCacheManager(persistent_path=path)
    assert manager.persistent.max_bytes == limit
    manager.close()
    manager = ResultCacheManager(persistent_path=path, persistent_bytes=7000)
    assert manager.persistent.max_bytes == 7000
    manager.close()


def test_memory_only_has_no_file_to_limit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manager = ResultCacheManager(persistence_enabled=False, persistent_bytes=1)
    manager.set(namespace="t", version="v", cache_key="k", value=1)
    assert manager.get(namespace="t", version="v", cache_key="k") == 1
    manager.clear()
    manager.close()
    assert os.listdir(tmp_path) == []
