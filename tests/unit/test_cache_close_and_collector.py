"""The garbage collector can run at any moment, also while a cache is being closed."""

import gc
import threading

import pytest

from tooluniverse import ToolUniverse


class CollectingQueue:
    """The writer's queue, with the collector running just before something is put in."""

    def __init__(self, queue):
        self._queue = queue

    def put(self, item):
        gc.collect()
        self._queue.put(item)

    def __getattr__(self, name):
        return getattr(self._queue, name)


@pytest.mark.parametrize("step", ["close", "store"])
def test_a_destructor_inside_the_cache_does_not_lock_itself_out(
    tmp_path, monkeypatch, step
):
    monkeypatch.setenv("TOOLUNIVERSE_CACHE_PATH", str(tmp_path / "c.sqlite"))
    gc.disable()  # until the queue asks for it
    try:
        tu = ToolUniverse(tool_files={}, keep_default_tools=False)
        cache = tu.cache_manager
        cache.set(namespace="n", version="1", cache_key="first", value=1)
        cache._queue = CollectingQueue(cache._queue)
        tu.itself = tu  # only the collector can free it
        del tu

        def work():
            if step == "store":
                cache.set(namespace="n", version="1", cache_key="second", value=2)
            cache.close()

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        thread.join(10)
        assert not thread.is_alive(), "the cache waits for itself"
    finally:
        gc.enable()
