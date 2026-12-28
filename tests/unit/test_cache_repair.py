"""The result cache: private copies, the writer thread, forks, version hashes, reconfiguration."""

import asyncio
import hashlib
import inspect
import json
import os
import pickle
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from contextlib import closing

import pytest

from tooluniverse.cache.result_cache_manager import ResultCacheManager

pytestmark = pytest.mark.unit

KEY = {"namespace": "tool", "version": "v1", "cache_key": "key"}


@pytest.fixture
def cache_path(tmp_path):
    return str(tmp_path / "cache.sqlite")


@pytest.fixture
def manager(cache_path):
    manager = ResultCacheManager(persistent_path=cache_path)
    yield manager
    manager.close()


def _keys_on_disk(path):
    with closing(sqlite3.connect(path)) as conn:
        rows = conn.execute("SELECT cache_key FROM cache_entries").fetchall()
    return {row[0].split("::")[-1] for row in rows}


def _store(manager, *keys):
    for key in keys:
        manager.set(namespace="tool", version="v1", cache_key=key, value=key)


def _finishes(function):
    """Run function in a thread; False if it is still waiting after 30 seconds."""
    thread = threading.Thread(target=function, daemon=True)
    thread.start()
    thread.join(30)
    return not thread.is_alive()


def _run_script(source, *args):
    """Run source in a Python of its own and return what it printed."""
    done = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", textwrap.dedent(source), *args],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.split()


class _Unreadable:
    """Pickles, but cannot be rebuilt."""

    def __reduce__(self):
        return (int, ("not a number",))


# --- every caller gets an answer of its own ---------------------------------


def test_changing_an_answer_does_not_change_the_cache(manager, cache_path):
    """Neither the first caller's object nor a cached answer is shared, in memory or on disk."""
    first = {"data": [1]}
    with manager.persistent._lock:  # the writer cannot write before the change
        manager.set(**KEY, value=first)
        first["data"].append("first caller")
    second = manager.get(**KEY)
    assert second == {"data": [1]}
    second["data"].append("second caller")
    assert manager.get(**KEY) == {"data": [1]}

    manager.flush()
    manager.memory.clear()
    from_disk = manager.get(**KEY)
    assert from_disk == {"data": [1]}
    from_disk["data"].append("reader of the disk")
    assert manager.get(**KEY) == {"data": [1]}


def test_an_answer_that_cannot_be_pickled_stays_in_memory(manager, cache_path):
    """It is returned as the object it is, and the disk goes on working for the others."""
    value = {"lock": threading.Lock()}
    manager.set(**KEY, value=value)
    assert manager.get(**KEY) is value
    manager.set(**{**KEY, "cache_key": "other"}, value=1)
    manager.flush()
    assert _keys_on_disk(cache_path) == {"other"}


def test_an_answer_that_cannot_be_rebuilt_is_a_miss(manager):
    """An unreadable entry costs its own answer, not the disk layer."""
    manager.set(**KEY, value=_Unreadable())
    assert manager.get(**KEY) is None
    manager.flush()
    manager.memory.clear()
    assert manager.get(**KEY) is None
    assert manager.persistent is not None
    _store(manager, "other")
    assert [entry["value"] for entry in manager.dump()] == ["other"]
    manager.set(**KEY, value="new")
    assert manager.get(**KEY) == "new"


def test_a_stored_value_that_is_not_bytes_is_a_miss(cache_path):
    with closing(ResultCacheManager(persistent_path=cache_path)) as first:
        _store(first, "key")
    with closing(sqlite3.connect(cache_path)) as conn:
        conn.execute("UPDATE cache_entries SET value = 7")
        conn.commit()
    with closing(ResultCacheManager(persistent_path=cache_path)) as second:
        assert second.get(**KEY) is None


def test_memory_is_limited_by_bytes_too():
    """The oldest go first, and one huge answer does not push out the others."""
    manager = ResultCacheManager(persistence_enabled=False, memory_bytes=5000)
    keys = [str(number) for number in range(8)]
    for key in keys + ["7", "7"]:  # storing a key again does not count twice
        manager.set(namespace="tool", version="v1", cache_key=key, value=b"x" * 1000)
    manager.set(**KEY, value=b"x" * 6000)
    held = [k for k in [*keys, "key"] if manager.get(**{**KEY, "cache_key": k})]
    assert held == ["4", "5", "6", "7"]
    manager.close()


def test_a_file_written_by_an_older_version_is_read(cache_path):
    """Table and pickles as version 1.6 wrote them."""
    with closing(sqlite3.connect(cache_path)) as conn, conn:
        conn.execute(
            "CREATE TABLE cache_entries (cache_key TEXT PRIMARY KEY, namespace TEXT NOT NULL,"
            " version TEXT, value BLOB NOT NULL, ttl INTEGER, created_at REAL NOT NULL,"
            " last_accessed REAL NOT NULL, expires_at REAL, hit_count INTEGER NOT NULL DEFAULT 0)"
        )
        conn.execute(
            "INSERT INTO cache_entries VALUES ('tool::v1::key', 'tool', 'v1', ?, NULL, 1, 1, NULL, 0)",
            (pickle.dumps({"data": 1}, protocol=5),),
        )
    manager = ResultCacheManager(persistent_path=cache_path)
    assert manager.get(**KEY) == {"data": 1}
    assert [entry["value"] for entry in manager.dump()] == [{"data": 1}]
    manager.close()


# --- the writer thread ------------------------------------------------------


def test_the_writer_starts_with_the_first_store(manager):
    """A manager that stores nothing has no thread."""
    assert manager.get(**KEY) is None
    manager.flush()
    assert manager._worker_thread is None
    _store(manager, "a")
    assert manager._worker_thread.is_alive()


def test_closing_does_not_wait_for_a_poll(cache_path):
    """Every close took half a second when the writer looked twice a second.

    The quickest of 20 counts, so a busy machine does not matter.
    """
    waits = []
    for number in range(20):
        manager = ResultCacheManager(persistent_path=cache_path)
        _store(manager, str(number))
        start = time.monotonic()
        manager.close()
        waits.append(time.monotonic() - start)
    assert min(waits) < 0.25
    assert len(_keys_on_disk(cache_path)) == 20


def test_nothing_waits_for_ever_after_close(manager, cache_path):
    """The writer is gone; stores, flush, clear, dump and close still return."""
    _store(manager, "early")
    manager.close()

    def use_after_close():
        _store(manager, "late")
        manager.flush()
        list(manager.dump())
        manager.clear()
        manager.close()

    assert _finishes(use_after_close)
    assert _keys_on_disk(cache_path) == {"early"}


def test_flush_returns_when_the_writer_stops_first(manager):
    """A flush that lost the race against close() has its marker behind the stop sign."""
    _store(manager, "a")
    manager._queue.put(None)
    manager._worker_thread.join(30)
    assert _finishes(manager.flush)


def test_a_full_queue_loses_nothing_and_can_be_closed(cache_path):
    """Stores beyond the limit are written by the caller; the stop sign still fits."""
    manager = ResultCacheManager(persistent_path=cache_path, async_queue_size=1)
    keys = {str(number) for number in range(10)}
    with manager.persistent._lock:  # blocks the writer, not this thread
        _store(manager, *keys)
    assert _finishes(manager.close)
    assert _keys_on_disk(cache_path) == keys


@pytest.mark.parametrize("async_persist", [True, False])
def test_a_failing_disk_costs_no_answer(cache_path, monkeypatch, async_persist):
    """After a write error the manager goes on in memory and closes."""
    manager = ResultCacheManager(
        persistent_path=cache_path, async_persist=async_persist
    )

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("disk is full")

    monkeypatch.setattr(manager.persistent, "set", fail)
    _store(manager, "a", "b", "key")
    assert _finishes(manager.flush)
    assert manager.persistent is None
    _store(manager, "c")
    assert manager.get(**KEY) == "key"
    assert _finishes(manager.close)


def test_close_in_the_writer_itself(manager, cache_path, monkeypatch):
    """The garbage collector may run ToolUniverse.__del__ in the writer thread."""
    write = manager.persistent.set
    all_queued = threading.Event()

    def close_then_write(**job):
        assert all_queued.wait(30)
        manager.close()
        write(**job)

    monkeypatch.setattr(manager.persistent, "set", close_then_write)
    _store(manager, "a", "b", "c")
    all_queued.set()
    manager._worker_thread.join(30)
    assert not manager._worker_thread.is_alive()
    assert _keys_on_disk(cache_path) == {"a", "b", "c"}


def test_stores_survive_the_end_of_the_interpreter(cache_path):
    """Nobody calls close(); some stores come while the interpreter exits."""
    _run_script(
        """
        import atexit, sys
        managers = {}
        def store(manager, *keys):
            for key in keys:
                managers[manager].set(namespace="tool", version="v1", cache_key=key, value=key)
        atexit.register(lambda: store("a", "after the clean-up"))  # runs last
        from tooluniverse.cache.result_cache_manager import ResultCacheManager
        managers.update({name: ResultCacheManager(persistent_path=sys.argv[1]) for name in "ab"})
        atexit.register(lambda: store("a", "late"))
        atexit.register(lambda: store("b", "first of its manager"))
        store("a", *map(str, range(50)))
        """,
        cache_path,
    )
    stored = {str(number) for number in range(50)} | {"late", "first of its manager"}
    assert _keys_on_disk(cache_path) == stored


# --- fork -------------------------------------------------------------------


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs os.fork")
def test_a_forked_child_uses_the_cache_on_its_own(cache_path):
    """It has no writer thread and may not use the parent's connection."""
    _run_script(
        """
        import os, signal, sys, threading
        from tooluniverse.cache.result_cache_manager import ResultCacheManager

        def store(key):
            manager.set(namespace="tool", version="v1", cache_key=key, value=key)

        def read(key):
            manager.memory.clear()
            return manager.get(namespace="tool", version="v1", cache_key=key)

        def busy():
            with manager.singleflight_guard("busy"), manager.memory._lock:
                inside.set()
                forked.wait()

        manager = ResultCacheManager(persistent_path=sys.argv[1])
        store("before")
        manager.flush()
        with manager.persistent._lock:
            store("queued at the fork")
            inside, forked = threading.Event(), threading.Event()
            threading.Thread(target=busy).start()
            inside.wait()
            child = os.fork()
        if child == 0:
            signal.alarm(30)  # ends a child that waits for ever
            assert getattr(manager.persistent, "_open_conn", None) is None
            for number in range(20):
                store(f"child {number}")
            assert read("before") == "before"
            with manager.singleflight_guard("busy"):
                pass
            manager.close()
            os._exit(0)
        forked.set()
        assert os.waitpid(child, 0)[1] == 0
        store("after")
        assert read("child 19") == "child 19"
        manager.close()
        """,
        cache_path,
    )
    keys = {f"child {number}" for number in range(20)}
    assert _keys_on_disk(cache_path) == keys | {"before", "queued at the fork", "after"}


# --- version hashes ---------------------------------------------------------


def test_the_source_of_a_class_is_read_once(monkeypatch):
    """Tools of one class share it, and the hash is the one stored answers have."""
    from tooluniverse.base_tool import BaseTool

    class Tool(BaseTool):
        STATIC_CACHE_VERSION = "7"

    source = inspect.getsource(Tool)
    reads = []
    monkeypatch.setattr(inspect, "getsource", lambda item: reads.append(item) or source)
    schemas = [{"type": "object", "properties": {"b": {}, "a": {}}}, {}, {"n": 1}]
    versions = [
        Tool({"name": f"tool{number}", "parameter": schema}).get_cache_version()
        for number, schema in enumerate(schemas)
    ]
    assert versions == [
        hashlib.sha256(
            ("7" + source + json.dumps(schema, sort_keys=True)).encode()
        ).hexdigest()[:16]
        for schema in schemas
    ]
    assert reads == [Tool]

    monkeypatch.setattr(Tool, "STATIC_CACHE_VERSION", "8")
    assert Tool({"name": "tool0", "parameter": {}}).get_cache_version() != versions[1]


# --- cache settings of a profile --------------------------------------------


def test_new_cache_settings_close_the_old_manager(cache_env):
    """The old one gives back its thread and file; what it stored is kept."""
    from tooluniverse import ToolUniverse

    tu = ToolUniverse(tool_files={}, keep_default_tools=False)
    old = tu.cache_manager
    _store(old, "key")
    writer = old._worker_thread
    tu._apply_cache_config({"memory_size": 9})
    assert tu.cache_manager is not old
    assert tu.cache_manager.memory.max_size == 9
    assert not writer.is_alive()
    assert old.stats()["persistent"] == {"enabled": False}
    assert tu.cache_manager.get(**KEY) == "key"
    tu.close()


def test_closing_while_other_threads_read(cache_env):
    """Closing the sqlite connection under a running query crashed Python."""
    printed = _run_script(
        """
        import sys, threading
        from tooluniverse import ToolUniverse
        from tooluniverse.base_tool import BaseTool

        class Echo(BaseTool):
            def run(self, arguments=None, **kwargs):
                return {"status": "success", "data": arguments["n"]}

        tu = ToolUniverse(tool_files={}, keep_default_tools=False)
        tu.register_custom_tool(Echo, tool_config={
            "name": "Echo", "type": "Echo", "description": "d",
            "parameter": {"type": "object", "properties": {"n": {"type": "integer"}}}})
        stop, wrong = threading.Event(), []

        def call(n):
            while not stop.is_set():
                n = (n + 1) % 300
                answer = tu.run_one_function({"name": "Echo", "arguments": {"n": n}}, use_cache=True)
                if answer != {"status": "success", "data": n}:
                    wrong.append(answer)

        callers = [threading.Thread(target=call, args=(n,)) for n in (0, 100, 200)]
        for caller in callers:
            caller.start()
        for number in range(30):
            stop.wait(0.02)
            tu._apply_cache_config({"memory_size": 5 + number % 2})
        disk_alive = tu.cache_manager.persistent is not None
        tu.close()
        stop.wait(0.02)
        stop.set()
        for caller in callers:
            caller.join()
        print("wrong", len(wrong), "disk", disk_alive)
        """
    )
    assert printed[-4:] == ["wrong", "0", "disk", "True"]


# --- tools without cache methods --------------------------------------------


@pytest.mark.parametrize("way", ["sync", "async", "batch"])
def test_use_cache_with_a_tool_that_has_no_cache_methods(cache_env, way):
    """Some tool classes do not inherit from BaseTool; they run uncached."""
    from tooluniverse import ToolUniverse

    class Plain:
        def __init__(self, tool_config):
            pass

        def run(self, arguments=None):
            return {"status": "success", "data": arguments["n"]}

    tu = ToolUniverse(tool_files={}, keep_default_tools=False)
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
    config = {"name": "Plain", "type": "Plain", "description": "d", "parameter": schema}
    tu.register_custom_tool(Plain, tool_config=config)
    call = {"name": "Plain", "arguments": {"n": 1}}
    if way == "sync":
        answer = tu.run_one_function(call, use_cache=True)
    elif way == "async":
        answer = asyncio.run(tu.run_one_function_async(call, use_cache=True))
    else:
        answer = tu.run([call], use_cache=True)[0]
    assert answer == {"status": "success", "data": 1}
    tu.close()
