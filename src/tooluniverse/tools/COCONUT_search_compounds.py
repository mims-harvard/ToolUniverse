"""
COCONUT_search_compounds

Search COCONUT (COlleCtion of Open NatUral producTs, the largest open aggregated natural-product ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def COCONUT_search_compounds(
    query: str,
    search_type: Optional[str] = "name",
    limit: Optional[int] = 10,
    page: Optional[int] = 1,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search COCONUT (COlleCtion of Open NatUral producTs, the largest open aggregated natural-product ...

    Parameters
    ----------
    query : str
        Search text: a compound name (search_type='name'), a SMILES string (search_ty...
    search_type : str
        Interpretation of query. 'name' text search; 'smiles' structure search; 'inch...
    limit : int
        Results per page (1-100).
    page : int
        1-based page number; continue while metadata.has_more is true.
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
            "search_type": search_type,
            "limit": limit,
            "page": page,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "COCONUT_search_compounds",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["COCONUT_search_compounds"]
