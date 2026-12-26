"""Connections that a forked child must not share with its parent.

A forked child inherits the open connections of every ``requests.Session``. If it uses one,
it and its parent write on the same connection, and each can read the answer to the other's
question. Tools keep their sessions in attributes and a few modules keep one in a global, so
those places are looked through, and each session found starts in the child with empty
connection pools. Only sessions held by this package are touched; headers, cookies, retries
and logins stay as they are.
"""

import itertools
import os
import sys
import weakref

# By id, because a tool need not be hashable.
_HOLDERS: "weakref.WeakValueDictionary" = weakref.WeakValueDictionary()
_adapters: list = []


def reset_sessions_after_fork(holder) -> None:
    """In forked children, empty the pools of the sessions in ``holder``'s attributes."""

    _HOLDERS[id(holder)] = holder


def _find_adapters() -> None:
    # In the parent: a child would copy each memory page this reads, 2 MB and several ms.
    global _adapters
    requests = sys.modules.get("requests")
    if requests is None:
        return
    modules = [
        module
        for name, module in list(sys.modules.items())
        if name.startswith("tooluniverse")
        and "requests" in getattr(module, "__dict__", ())
    ]
    found = {}
    # valuerefs() is one step; values() fails if another thread creates a tool meanwhile.
    holders = [holder for ref in _HOLDERS.valuerefs() if (holder := ref()) is not None]
    for holder in itertools.chain(holders, modules):
        for value in list(vars(holder).values()):
            # Not isinstance(), which would make a lazy proxy load what it stands for.
            if issubclass(type(value), requests.Session):
                for adapter in list(value.adapters.values()):
                    if isinstance(adapter, requests.adapters.HTTPAdapter):
                        found[id(adapter)] = weakref.ref(adapter)
    _adapters = list(found.values())


def _start_empty() -> None:
    failure = None
    for reference in _adapters:
        adapter = reference()
        if adapter is not None:
            try:
                # What unpickling does: same settings, new pools. It does not wait for the
                # old pools' locks, which another thread may have held during the fork.
                adapter.__setstate__(adapter.__getstate__())
            except Exception as error:
                failure = error
    if failure is not None:
        raise failure  # Python reports it on stderr and the child goes on


if hasattr(os, "register_at_fork"):  # not on Windows, which cannot fork
    os.register_at_fork(before=_find_adapters, after_in_child=_start_empty)
