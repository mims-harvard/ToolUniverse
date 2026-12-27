"""
GEO_search_atacseq_datasets

Search NCBI GEO GSE series for ATAC-seq datasets with exact offset pagination. Returns GSE access...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def GEO_search_atacseq_datasets(
    query: Optional[str] = None,
    organism: Optional[str | int] = "Homo sapiens",
    limit: Optional[int] = 20,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search NCBI GEO GSE series for ATAC-seq datasets with exact offset pagination. Returns GSE access...

    Parameters
    ----------
    query : str
        Search query (e.g., 'T cell differentiation', 'liver hepatocyte', 'hematopoie...
    organism : str | int
        Organism scientific name (e.g., 'Homo sapiens', 'Mus musculus'). Common name ...
    limit : int
        Maximum number of results to return (1-100).
    offset : int
        Zero-based GSE result offset. Continue with data.next_offset.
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
            "organism": organism,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "GEO_search_atacseq_datasets",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["GEO_search_atacseq_datasets"]
