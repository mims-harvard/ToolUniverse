"""
PDBeSearch_search_by_organism

Search PDBe Solr records filtered by organism, optionally combined with a keyword. Results are de...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PDBeSearch_search_by_organism(
    organism: str | int,
    query: Optional[str] = None,
    limit: Optional[int] = None,
    start: Optional[int] = 0,
    sort_by: Optional[str] = "relevance",
    max_rows_scanned: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search PDBe Solr records filtered by organism, optionally combined with a keyword. Results are de...

    Parameters
    ----------
    organism : str | int
        Scientific name of organism. Examples: 'Homo sapiens', 'Escherichia coli', 'M...
    query : str
        Optional keyword query to combine with organism filter. Examples: 'kinase', '...
    limit : int
        Unique PDB entries per page (1-10000, default 10). Invalid values return an e...
    start : int
        Zero-based offset into the deduplicated list of PDB entries (default 0).
    sort_by : str
        Result ordering. 'relevance' (default) ranks by how well the entry matches `q...
    max_rows_scanned : int
        Safety cap on entity-level Solr rows read while collecting unique PDB entries...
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
            "organism": organism,
            "query": query,
            "limit": limit,
            "start": start,
            "sort_by": sort_by,
            "max_rows_scanned": max_rows_scanned,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PDBeSearch_search_by_organism",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PDBeSearch_search_by_organism"]
