"""A provider's bulk file, kept on disk instead of in memory.

Some databases publish one table and no search API. Holding the parsed table
costs a process hundreds of megabytes for good; reading the file again for each
question costs a fraction of a second.
"""

import os
import tempfile
import threading
import time
from typing import Dict, Optional

import requests

from .utils import get_user_cache_dir

_LOCK = threading.Lock()


def cached_download(
    url: str,
    name: str,
    max_age: float,
    timeout: int,
    headers: Optional[Dict[str, str]] = None,
) -> str:
    """Path of a local copy of ``url`` that is at most ``max_age`` seconds old.

    Raises what requests raises when the file cannot be fetched. All processes
    of a user share the copy, so it appears under its name only when it is
    complete.
    """
    folder = os.path.join(get_user_cache_dir(), "downloads")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:  # no writable home, as in some containers
        folder = tempfile.gettempdir()
    path = os.path.join(folder, name)
    with _LOCK:
        try:
            if time.time() - os.path.getmtime(path) < max_age:
                return path
        except OSError:
            pass  # not downloaded yet
        part = f"{path}.{os.getpid()}"
        try:
            with requests.get(
                url, headers=headers, timeout=timeout, stream=True
            ) as response:
                response.raise_for_status()
                with open(part, "wb") as file:
                    for chunk in response.iter_content(chunk_size=1 << 20):
                        file.write(chunk)
            os.replace(part, path)
        finally:
            if os.path.exists(part):
                os.remove(part)
    return path
