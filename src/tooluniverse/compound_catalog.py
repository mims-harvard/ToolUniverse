"""Give a tool that calls other tools the catalogue that is already loaded.

The ``gather_*`` tools and their relatives each built a ``ToolUniverse()`` and called
``load_tools()`` on every call: seconds of parsing and a second copy of the whole
catalogue in memory, held for as long as the slowest database took to answer.
"""

import threading
from typing import Any


def loaded_catalog(tooluniverse: Any = None) -> Any:
    """The catalogue a compound tool should call its sub-tools through.

    Without a running ``tooluniverse`` (a tool class used on its own), or when that one
    rewrites results through output hooks, this is a fresh, fully loaded instance.
    """
    if tooluniverse is None or tooluniverse.hooks_enabled:
        return _fresh()
    return _LoadedCatalog(tooluniverse)


def _fresh() -> Any:
    from .execute_function import ToolUniverse

    instance = ToolUniverse()
    instance.load_tools()
    return instance


class _LoadedCatalog:
    """Calls the running instance, and loads the full catalogue only for a tool it lacks."""

    def __init__(self, tooluniverse: Any):
        self._running = tooluniverse
        self._full = None
        self._loading = threading.Lock()

    def run_one_function(self, call: dict) -> Any:
        name = call.get("name")
        # A tool held back for a missing key is known to the running instance too, and it
        # answers with the name of the key.
        if (
            name in self._running.all_tool_dict
            or name in self._running._excluded_api_key_tools
        ):
            return self._running.run_one_function(call)
        # Sub-tools may be called from several threads; one of them loads.
        with self._loading:
            if self._full is None:
                self._full = _fresh()
        return self._full.run_one_function(call)
