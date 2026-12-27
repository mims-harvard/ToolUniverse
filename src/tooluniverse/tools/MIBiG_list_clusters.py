"""
MIBiG_list_clusters

List biosynthetic gene clusters (BGCs) from the MIBiG repository, the standard collection of expe...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def MIBiG_list_clusters(
    search_term: Optional[str] = None,
    limit: Optional[int] = 50,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    List biosynthetic gene clusters (BGCs) from the MIBiG repository, the standard collection of expe...

    Parameters
    ----------
    search_term : str
        Optional text matched against accession, product names, biosynthetic classes ...
    limit : int
        Maximum clusters per page (default 50).
    offset : int
        Zero-based cluster offset; continue with metadata.next_offset while metadata....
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
        for k, v in {
            "search_term": search_term,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "MIBiG_list_clusters",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["MIBiG_list_clusters"]
