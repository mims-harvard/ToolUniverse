"""
kegg_list_organisms

List the organisms in the KEGG database, or look one up with keyword. Returns organism codes, nam...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def kegg_list_organisms(
    keyword: Optional[str] = None,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    List the organisms in the KEGG database, or look one up with keyword. Returns organism codes, nam...

    Parameters
    ----------
    keyword : str
        Optional: only organisms whose scientific or common name contains this text, ...
    limit : int
        Maximum number of KEGG genomes to return (default 100). The reply reports tot...
    offset : int
        How many rows to skip, for paging through total_found.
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
        for k, v in {"keyword": keyword, "limit": limit, "offset": offset}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "kegg_list_organisms",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["kegg_list_organisms"]
