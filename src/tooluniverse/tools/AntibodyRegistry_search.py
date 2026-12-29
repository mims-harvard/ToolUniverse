"""
AntibodyRegistry_search

Search the Antibody Registry (antibodyregistry.org, a SciCrunch/RRID resource of 3M+ research ant...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def AntibodyRegistry_search(
    query: str,
    size: Optional[int] = 10,
    page: Optional[int] = 1,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search the Antibody Registry (antibodyregistry.org, a SciCrunch/RRID resource of 3M+ research ant...

    Parameters
    ----------
    query : str
        Full-text search term: a target (e.g. 'GFAP', 'CD3'), antibody name, vendor, ...
    size : int
        Number of results per page (1-500, default 10). The official API rejects valu...
    page : int
        One-based result page (default 1). Continue with metadata.next_page while met...
    limit : int
        Alias for size. Number of results per page (1-500).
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
        for k, v in {"query": query, "size": size, "page": page, "limit": limit}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "AntibodyRegistry_search",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["AntibodyRegistry_search"]
