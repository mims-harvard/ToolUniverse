"""A dropped ToolUniverse never makes the thread that collects it wait.

The garbage collector runs a destructor in whichever thread it likes. If that is the
writer of another cache while a third thread forks and holds the locks of all caches,
waiting in the destructor stopped the whole program for ever.
"""

import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

import tooluniverse
from tooluniverse.cache.result_cache_manager import ResultCacheManager

pytestmark = pytest.mark.unit

STORE = {"namespace": "n", "version": "1", "cache_key": "k"}


def _python(code, tmp_path):
    source = str(Path(tooluniverse.__file__).parents[1])
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code), str(tmp_path / "c.sqlite")],
        env={**os.environ, "PYTHONPATH": source, "TOOLUNIVERSE_CACHE_DIR": ""},
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
@pytest.mark.parametrize("has_writer", [True, False])
def test_a_fork_returns_while_a_writer_collects_another_universe(tmp_path, has_writer):
    done = _python(
        f"""
        import faulthandler, gc, os, sys, threading, time, weakref
        from tooluniverse import ToolUniverse
        from tooluniverse.cache import result_cache_manager as caches

        faulthandler.dump_traceback_later(20, exit=True)
        universes = []
        for _ in range(2):
            tu = ToolUniverse(tool_files={{}}, keep_default_tools=False)
            tu.cache_manager.close()
            tu.cache_manager = caches.ResultCacheManager(persistent_path=sys.argv[1])
            if {has_writer}:
                tu.cache_manager.set(namespace="n", version="1", cache_key="k", value=1)
                tu.cache_manager.flush()
            universes.append(tu)
        del tu
        # A fork locks the caches in this order
        first = next(
            m for m in caches._active_cache_managers
            if any(m is u.cache_manager for u in universes)
        )
        universes.sort(key=lambda u: u.cache_manager is not first)
        dropped, other = universes
        gone = weakref.ref(dropped)
        del universes, first
        inside = threading.Event()

        def write():
            global dropped
            with other.cache_manager.persistent._lock:
                inside.set()
                time.sleep(0.5)  # the main thread forks and waits for this lock
                del dropped
                gc.collect()
                assert gone() is None

        writer = threading.Thread(target=write)
        writer.start()
        inside.wait()
        child = os.fork()
        if child == 0:
            os._exit(0)
        os.waitpid(child, 0)
        writer.join()
        assert gone() is None
        print("returned")
        """,
        tmp_path,
    )
    assert "returned" in done.stdout, done.stderr[-3000:]


def test_the_writer_finishes_the_queue_and_closes_the_file(tmp_path):
    path = str(tmp_path / "c.sqlite")
    manager = ResultCacheManager(persistent_path=path)
    persistent = manager.persistent
    with persistent._lock:  # the writer cannot write yet
        manager.set(**STORE, value="kept")
        worker = manager._worker_thread
        # Would never return if it waited for the writer or for the lock
        other = threading.Thread(target=manager.close_without_waiting)
        other.start()
        other.join(10)
        assert not other.is_alive()
    worker.join(10)
    assert not worker.is_alive() and persistent._open_conn is None

    again = ResultCacheManager(persistent_path=path)
    assert again.get(**STORE) == "kept"
    again.close()


def test_a_cache_that_never_stored_closes_at_once(tmp_path):
    manager = ResultCacheManager(persistent_path=str(tmp_path / "c.sqlite"))
    manager.close_without_waiting()
    assert manager.persistent._open_conn is None
    manager.close()


def test_answers_of_a_dropped_universe_are_on_disk_after_the_program(tmp_path):
    code = """
        import gc, sys
        from tooluniverse import ToolUniverse
        from tooluniverse.cache.result_cache_manager import ResultCacheManager

        tu = ToolUniverse(tool_files={}, keep_default_tools=False)
        tu.cache_manager.close()
        tu.cache_manager = ResultCacheManager(persistent_path=sys.argv[1])
        for i in range(2000):
            tu.cache_manager.set(namespace="n", version="1", cache_key=str(i), value=i)
        del tu
        gc.collect()
    """
    done = _python(code, tmp_path)
    assert done.returncode == 0, done.stderr
    manager = ResultCacheManager(persistent_path=str(tmp_path / "c.sqlite"))
    assert manager.stats()["persistent"]["entries"] == 2000
    manager.close()
