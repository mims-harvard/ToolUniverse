"""
snomed_search_concepts

Search for SNOMED CT concepts using UMLS. Returns matching concepts with descriptions. Requires f...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def snomed_search_concepts(
    query: str,
    pageSize: Optional[int] = None,
    pageNumber: Optional[int] = 1,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search for SNOMED CT concepts using UMLS. Returns matching concepts with descriptions. Requires f...

    Parameters
    ----------
    query : str
        Search query (concept name or SNOMED CT code)
    pageSize : int
        How many results per page, 1-200, default 200. NLM's documentation calls this...
    pageNumber : int
        Which page of results to read, from 1. NLM's documentation no longer lists th...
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
            "pageSize": pageSize,
            "pageNumber": pageNumber,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "snomed_search_concepts",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["snomed_search_concepts"]
