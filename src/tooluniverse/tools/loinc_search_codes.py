"""
loinc_search_codes

Search for LOINC (Logical Observation Identifiers Names and Codes) codes using UMLS. Returns matc...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def loinc_search_codes(
    query: str,
    pageSize: Optional[int] = None,
    pageNumber: Optional[int] = 1,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search for LOINC (Logical Observation Identifiers Names and Codes) codes using UMLS. Returns matc...

    Parameters
    ----------
    query : str
        Search query (test name, component, or LOINC code)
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
            "name": "loinc_search_codes",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["loinc_search_codes"]
