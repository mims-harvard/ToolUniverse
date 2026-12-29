"""
GtoPdb_search_targets

Find a pharmacological drug target in the Guide to Pharmacology (GtoPdb) by name or gene symbol: ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def GtoPdb_search_targets(
    name: Optional[str] = None,
    gene_symbol: Optional[str] = None,
    type_: Optional[str] = None,
    query: Optional[str] = None,
    limit: Optional[int] = 25,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Find a pharmacological drug target in the Guide to Pharmacology (GtoPdb) by name or gene symbol: ...

    Parameters
    ----------
    name : str
        Target name to search, e.g. 'dopamine', 'serotonin receptor', 'TRPV1', 'carbo...
    gene_symbol : str
        HGNC gene symbol for an exact lookup, e.g. 'CHRNA7', 'GRIN2B', 'HTR6'. Case i...
    type_ : str
        Not available and refused with an explanation: GtoPdb's target classification...
    query : str
        Alias for 'name'.
    limit : int
        Records on this page (1-200; default 25).
    offset : int
        Zero-based offset. Continue with next_offset while has_more is true.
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
            "name": name,
            "gene_symbol": gene_symbol,
            "type": type_,
            "query": query,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "GtoPdb_search_targets",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["GtoPdb_search_targets"]
