"""
Gramene_search_genes

Search plant genes across the reference crop genomes in Gramene release 70 (267 genomes, 16.1 mil...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Gramene_search_genes(
    query: str,
    taxon_id: Optional[int] = None,
    rows: Optional[int] = None,
    start: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search plant genes across the reference crop genomes in Gramene release 70 (267 genomes, 16.1 mil...

    Parameters
    ----------
    query : str
        Gene symbol, name, description keyword, or gene ID (e.g., 'waxy', 'LEAFY', 'O...
    taxon_id : int
        Optional NCBI taxonomy id to restrict results to one species (e.g., 39947 for...
    rows : int
        Maximum number of gene records to return in one page (1-500, default 10). Use...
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
        for k, v in {
            "query": query,
            "taxon_id": taxon_id,
            "rows": rows,
            "start": start,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Gramene_search_genes",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Gramene_search_genes"]
