"""
CTD_get_gene_diseases

Get CTD's curated gene-disease associations: diseases a gene is a marker or mechanism of, or is t...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CTD_get_gene_diseases(
    input_terms: Optional[str] = None,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    query: Optional[str] = None,
    gene_symbol: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Get CTD's curated gene-disease associations: diseases a gene is a marker or mechanism of, or is t...

    Parameters
    ----------
    input_terms : str
        Official gene symbol or NCBI Gene ID (e.g. 'TP53', '7157').
    limit : int
        Maximum associations per page.
    offset : int
        Zero-based association offset; continue with metadata.next_offset while metad...
    query : str
        Gene symbol or name to search (alias for input_terms, e.g. TP53)
    gene_symbol : str
        Gene symbol (alias for input_terms, e.g. TP53)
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
            "input_terms": input_terms,
            "limit": limit,
            "offset": offset,
            "query": query,
            "gene_symbol": gene_symbol,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CTD_get_gene_diseases",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CTD_get_gene_diseases"]
