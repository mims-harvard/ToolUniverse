"""
IDSA_search_guidelines

Search Infectious Diseases Society of America (IDSA) and joint ASHP/IDSA/PIDS/SIDP clinical pract...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def IDSA_search_guidelines(
    query: str,
    limit: Optional[int] = 5,
    year_from: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> Any:
    """
    Search Infectious Diseases Society of America (IDSA) and joint ASHP/IDSA/PIDS/SIDP clinical pract...

    Parameters
    ----------
    query : str
        Infectious-disease topic or drug monitoring keywords (e.g., 'vancomycin thera...
    limit : int
        Maximum number of guidelines to return (default: 5, max: 15).
    year_from : int
        Optional earliest publication year filter (e.g., 2018).
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    Any
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {"query": query, "limit": limit, "year_from": year_from}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "IDSA_search_guidelines",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["IDSA_search_guidelines"]
