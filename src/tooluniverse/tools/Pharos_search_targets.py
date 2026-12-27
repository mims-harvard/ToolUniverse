"""
Pharos_search_targets

Search drug targets in Pharos by keyword, with an optional Target Development Level filter (Tclin...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Pharos_search_targets(
    query: str,
    tdl: Optional[str] = None,
    top: Optional[int] = 10,
    skip: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search drug targets in Pharos by keyword, with an optional Target Development Level filter (Tclin...

    Parameters
    ----------
    query : str
        Search query (gene name, protein name, or keyword)
    tdl : str
        Filter by Target Development Level. Tdark=understudied, Tbio=biological annot...
    top : int
        Targets per page (1-100). data.count gives the total.
    skip : int
        Zero-based offset into the matching targets. Continue with metadata.next_skip...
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
        for k, v in {"query": query, "tdl": tdl, "top": top, "skip": skip}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Pharos_search_targets",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Pharos_search_targets"]
