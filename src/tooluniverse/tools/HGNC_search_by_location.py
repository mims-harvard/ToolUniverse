"""
HGNC_search_by_location

Search HGNC for every gene mapped to a cytogenetic band. The upstream endpoint is unpaginated; th...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def HGNC_search_by_location(
    location: str,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search HGNC for every gene mapped to a cytogenetic band. The upstream endpoint is unpaginated; th...

    Parameters
    ----------
    location : str
        Cytogenetic band location. Examples: '17p13.1' (TP53 region), '17q21.31' (BRC...
    limit : int
        Maximum gene records per page (default 100). HGNC itself returns every match,...
    offset : int
        Zero-based record offset; continue with metadata.next_offset while metadata.h...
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
        for k, v in {"location": location, "limit": limit, "offset": offset}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "HGNC_search_by_location",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["HGNC_search_by_location"]
