"""
OpenNIH_search

Return citation-shaped canonical project-level NIH grant hits for OpenAI Deep Research compatibil...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenNIH_search(
    query: str,
    limit: Optional[int] = 20,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Return citation-shaped canonical project-level NIH grant hits for OpenAI Deep Research compatibil...

    Parameters
    ----------
    query : str
        Natural-language grant-title query.
    limit : int
        Rows in this page (1-50, default 20).
    offset : int
        Zero-based row offset for paging, capped at 10000. Continue with metadata.nex...
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {"query": query, "limit": limit, "offset": offset}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenNIH_search",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenNIH_search"]
