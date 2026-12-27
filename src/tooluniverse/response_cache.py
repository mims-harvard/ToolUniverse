"""Keep a large download for the next page.

Some services have no paging: the tool downloads the whole result and returns a
slice, so each further page used to repeat the download (ENCORI's targets of PTBP1
are 16 MB and take 110 s).
"""

import threading
import time
import zlib
from collections import OrderedDict
from typing import Any, Callable, Dict, Optional

MIN_CHARS = 500_000  # a smaller answer is quick to fetch again
MAX_BYTES = 64_000_000  # compressed, all entries together
TTL_SECONDS = 3600.0

_entries: "OrderedDict[tuple, tuple]" = OrderedDict()
_lock = threading.Lock()


def cached_text(
    url: str,
    params: Optional[Dict[str, Any]],
    fetch: Callable[[], str],
) -> str:
    """The text ``fetch`` returned for this request within the last hour.

    ``fetch`` raises for anything that is not a complete answer, so a failure is
    never kept.
    """
    key = (url, tuple(sorted((k, str(v)) for k, v in (params or {}).items())))
    with _lock:
        entry = _entries.get(key)
        if entry and time.monotonic() - entry[0] < TTL_SECONDS:
            _entries.move_to_end(key)
            return zlib.decompress(entry[1]).decode("utf-8")
    text = fetch()
    if isinstance(text, str) and len(text) >= MIN_CHARS:
        packed = zlib.compress(text.encode("utf-8"), 1)
        with _lock:
            _entries.pop(key, None)
            _entries[key] = (time.monotonic(), packed)
            while sum(len(e[1]) for e in _entries.values()) > MAX_BYTES:
                _entries.popitem(last=False)
    return text


def clear() -> None:
    """Forget every kept download."""
    with _lock:
        _entries.clear()
