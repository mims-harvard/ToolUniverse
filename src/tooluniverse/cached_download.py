"""A provider's bulk file, kept on disk instead of in memory.

Some databases publish one table and no search API. Holding the parsed table
costs a process hundreds of megabytes for good; reading the file again for each
question costs a fraction of a second.
"""

import collections
import os
import tempfile
import threading
import time
from typing import Dict, Optional

import requests

from .utils import get_user_cache_dir

# One lock per file: a download takes up to two minutes, and a question about
# another provider's table must not wait for it.
_LOCKS: Dict[str, threading.Lock] = collections.defaultdict(threading.Lock)
_LOCKS_LOCK = threading.Lock()

# How much of the file the header can be in.
_HEAD_BYTES = 8192


def _has_header(path: str, expect: str) -> bool:
    """Whether the file starts like the table and not like something else.

    A provider under maintenance answers 200 with an HTML page, which parses as
    a table of no rows: without this the tools answered "nothing found", and
    the page stayed in the cache for as long as the table would have.
    """
    try:
        with open(path, "rb") as file:
            return expect.encode() in file.read(_HEAD_BYTES)
    except OSError:
        return False


def cached_download(
    url: str,
    name: str,
    max_age: float,
    timeout: int,
    headers: Optional[Dict[str, str]] = None,
    expect: Optional[str] = None,
) -> str:
    """Path of a local copy of ``url`` that is at most ``max_age`` seconds old.

    ``expect`` is text the start of the file must contain, such as a column
    name: a file without it is not the table and is fetched again rather than
    read as a table of no rows.

    Raises what requests raises when the file cannot be fetched, and ValueError
    when the answer is not the table. All processes of a user share the copy, so
    it appears under its name only when it is complete.
    """
    folder = os.path.join(get_user_cache_dir(), "downloads")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:  # no writable home, as in some containers
        folder = tempfile.gettempdir()
    path = os.path.join(folder, name)
    with _LOCKS_LOCK:
        lock = _LOCKS[path]
    with lock:
        try:
            fresh = time.time() - os.path.getmtime(path) < max_age
        except OSError:
            fresh = False  # not downloaded yet
        if fresh and (expect is None or _has_header(path, expect)):
            return path
        part = f"{path}.{os.getpid()}"
        try:
            with requests.get(
                url, headers=headers, timeout=timeout, stream=True
            ) as response:
                response.raise_for_status()
                with open(part, "wb") as file:
                    for chunk in response.iter_content(chunk_size=1 << 20):
                        file.write(chunk)
            if expect is not None and not _has_header(part, expect):
                raise ValueError(
                    f"{url} did not answer with the expected table "
                    f"(no {expect!r} in its first {_HEAD_BYTES} bytes); "
                    "the provider may be down or have moved the file"
                )
            os.replace(part, path)
        finally:
            if os.path.exists(part):
                os.remove(part)
    return path
