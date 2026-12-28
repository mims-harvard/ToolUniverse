"""
ReactomeContent_search

Search Reactome for pathways, reactions, and biological entities by keyword. Performs free-text s...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ReactomeContent_search(
    query: str,
    species: Optional[str | int] = "Homo sapiens",
    types: Optional[str] = "Pathway",
    rows: Optional[int] = None,
    start: Optional[int] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search Reactome for pathways, reactions, and biological entities by keyword. Performs free-text s...

    Parameters
    ----------
    query : str
        Search query. Examples: 'apoptosis', 'TP53', 'cell cycle', 'DNA repair', 'ins...
    species : str | int
        Species name for filtering results. Default: 'Homo sapiens'. Other options: '...
    types : str
        Entity type to search. Options: 'Pathway', 'Reaction', 'Complex', 'Protein', ...
    rows : int
        Number of results to return per page (1-1000). Default 30. Queries often matc...
    start : int
        Zero-based offset of the first result to return, for paging through large res...
    limit : int
        Alias for rows, used when rows is not given.
    offset : int
        Alias for start, used when start is not given.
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
            "types": types,
            "rows": rows,
            "start": start,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ReactomeContent_search",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ReactomeContent_search"]
