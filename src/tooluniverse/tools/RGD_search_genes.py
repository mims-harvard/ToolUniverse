"""
RGD_search_genes

Search rat, human, or mouse genes through RGD/Alliance by symbol or keyword. Returns IDs, symbols...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def RGD_search_genes(
    query: str,
    species: Optional[str] = "rat",
    limit: Optional[int] = 10,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search rat, human, or mouse genes through RGD/Alliance by symbol or keyword. Returns IDs, symbols...

    Parameters
    ----------
    query : str
        Gene symbol or keyword (e.g., 'Brca1', 'Tp53', 'insulin')
    species : str
        Species to search: 'rat' (default), 'human', 'mouse', 'zebrafish', 'fly', 'wo...
    limit : int
        Maximum number of genes to return.
    offset : int
        Zero-based offset. Use metadata.next_offset while metadata.has_more is true; ...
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
        for k, v in {
            "query": query,
            "species": species,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "RGD_search_genes",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["RGD_search_genes"]
