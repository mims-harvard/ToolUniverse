"""
OrthoDB_search_groups

Search for orthologous groups by gene/protein name in OrthoDB v12 with server-backed offset pagin...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OrthoDB_search_groups(
    query: str,
    species: Optional[int | str] = None,
    level: Optional[int] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search for orthologous groups by gene/protein name in OrthoDB v12 with server-backed offset pagin...

    Parameters
    ----------
    query : str
        Gene or protein name to search. Examples: 'BRCA1', 'TP53', 'insulin', 'EGFR'.
    species : int | str
        NCBI taxonomy ID to filter by species. Examples: 9606 (human), 10090 (mouse),...
    level : int
        Taxonomic level for group definition. Examples: 7742 (Vertebrata), 33208 (Met...
    limit : int
        Page size (1-50). Default: 10.
    offset : int
        Zero-based result offset. Default 0; continue with data.next_offset.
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
        for k, v in {
            "query": query,
            "species": species,
            "level": level,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OrthoDB_search_groups",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OrthoDB_search_groups"]
