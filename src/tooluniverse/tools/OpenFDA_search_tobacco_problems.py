"""
OpenFDA_search_tobacco_problems

Search the FDA Center for Tobacco Products (CTP) Tobacco Problem Reports database via openFDA. Co...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenFDA_search_tobacco_problems(
    search: str,
    limit: Optional[int] = 5,
    skip: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search the FDA Center for Tobacco Products (CTP) Tobacco Problem Reports database via openFDA. Co...

    Parameters
    ----------
    search : str
        Lucene query over tobacco problem-report fields (e.g. 'tobacco_products:cigar...
    limit : int
        Maximum number of results (default 5, max 100)
    skip : int
        Number of results to skip; continue with metadata.next_skip (max 25000)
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
        for k, v in {"search": search, "limit": limit, "skip": skip}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenFDA_search_tobacco_problems",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenFDA_search_tobacco_problems"]
