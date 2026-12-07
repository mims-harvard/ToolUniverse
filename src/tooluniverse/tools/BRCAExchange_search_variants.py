"""
BRCAExchange_search_variants

Search BRCA Exchange for curated germline BRCA1/BRCA2 variants by gene symbol (BRCA1, BRCA2), HGV...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def BRCAExchange_search_variants(
    search_term: str,
    page_size: Optional[int] = None,
    page_num: Optional[int] = None,
    order_by: Optional[str] = None,
    direction: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search BRCA Exchange for curated germline BRCA1/BRCA2 variants by gene symbol (BRCA1, BRCA2), HGV...

    Parameters
    ----------
    search_term : str
        Gene symbol, HGVS cDNA/protein string, genomic coordinate, or known synonym. ...
    page_size : int
        Results per page (1-100, default 10).
    page_num : int
        Zero-based page index (default 0).
    order_by : str
        Field to sort by, e.g. 'Gene_Symbol' or 'Pathogenicity_expert' (optional).
    direction : str
        Sort direction when order_by is set: 'ascending' or 'descending' (default asc...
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
            "search_term": search_term,
            "page_size": page_size,
            "page_num": page_num,
            "order_by": order_by,
            "direction": direction,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "BRCAExchange_search_variants",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["BRCAExchange_search_variants"]
