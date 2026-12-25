"""The result cache: private copies, the writer thread, forks, version hashes, reconfiguration."""

import pickle
import sqlite3
import threading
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
    manager.set(**KEY, value="new")
    assert manager.get(**KEY) == "new"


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
