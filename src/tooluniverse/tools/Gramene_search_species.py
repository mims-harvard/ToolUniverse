"""
Gramene_search_species

Resolve plant species and taxonomy metadata in Gramene release 70. Search by scientific name, com...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Gramene_search_species(
    query: Optional[str] = None,
    rows: Optional[int] = None,
    start: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Resolve plant species and taxonomy metadata in Gramene release 70. Search by scientific name, com...

    Parameters
    ----------
    query : str
        Species scientific name, common name, or synonym (e.g., 'Oryza', 'maize'). Om...
    rows : int
        Maximum number of species records to return in one page (1-500, default 10).
    start : int
        Zero-based offset for pagination (default 0); pass the answer's next_start.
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
        for k, v in {"query": query, "rows": rows, "start": start}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Gramene_search_species",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Gramene_search_species"]
