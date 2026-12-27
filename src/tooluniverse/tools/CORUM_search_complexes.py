"""
CORUM_search_complexes

Search CORUM for experimentally characterised mammalian protein complexes by gene symbol, protein...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CORUM_search_complexes(
    query: str,
    size: Optional[int] = 20,
    page: Optional[int] = 1,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search CORUM for experimentally characterised mammalian protein complexes by gene symbol, protein...

    Parameters
    ----------
    query : str
        Gene symbol, protein name or complex name to search for (e.g. 'BRCA1', 'prote...
    size : int
        Results per page (1-100, default 20).
    page : int
        1-based page number (default 1).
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
        for k, v in {"query": query, "size": size, "page": page}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CORUM_search_complexes",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CORUM_search_complexes"]
