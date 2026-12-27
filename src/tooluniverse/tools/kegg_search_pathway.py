"""
kegg_search_pathway

Search KEGG pathways by keyword. Returns pathway IDs and descriptions matching the search term. R...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def kegg_search_pathway(
    keyword: str,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search KEGG pathways by keyword. Returns pathway IDs and descriptions matching the search term. R...

    Parameters
    ----------
    keyword : str
        Search keyword for pathway names or descriptions (e.g., 'diabetes', 'metaboli...
    limit : int
        Maximum number of pathways to return (default 100). The reply reports total_f...
    offset : int
        How many rows to skip, for paging through total_found.
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    list[Any] | dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {"keyword": keyword, "limit": limit, "offset": offset}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "kegg_search_pathway",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["kegg_search_pathway"]
