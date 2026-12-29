"""
EMA_search_medicines

Search European Medicines Agency (EMA) centrally authorised medicines by drug name, active substa...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def EMA_search_medicines(
    operation: Optional[str] = "search",
    query: Optional[str] = None,
    atc_code: Optional[str] = None,
    category: Optional[str] = None,
    medicine_status: Optional[str] = None,
    orphan_only: Optional[bool] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search European Medicines Agency (EMA) centrally authorised medicines by drug name, active substa...

    Parameters
    ----------
    operation : str
        Operation name (fixed: 'search').
    query : str
        Drug brand name, active substance/INN, therapeutic area, or indication keywor...
    atc_code : str
        Optional ATC code or prefix filter (e.g., 'B01AF02' or 'C07AB').
    category : str
        Optional category filter: 'Human' or 'Veterinary'.
    medicine_status : str
        Optional EMA status filter (e.g., 'Authorised', 'Withdrawn', 'Refused').
    orphan_only : bool
        If true, restrict results to EU-designated orphan medicines.
    limit : int
        Matching medicines to return per page, 1-50 (default 10). Use offset for the ...
    offset : int
        How many matches to skip, for paging (default 0). Continue with metadata.next...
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
            "operation": operation,
            "query": query,
            "atc_code": atc_code,
            "category": category,
            "medicine_status": medicine_status,
            "orphan_only": orphan_only,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "EMA_search_medicines",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["EMA_search_medicines"]
