"""
OpenFDADevice_search_recalls

Search openFDA's medical device recall database by device name, recalling firm, or free text. Ret...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenFDADevice_search_recalls(
    query: str,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    newest_first: Optional[bool] = None,
    code_info_characters: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search openFDA's medical device recall database by device name, recalling firm, or free text. Ret...

    Parameters
    ----------
    query : str
        Device name, recalling firm, or free text, e.g. 'pacemaker', 'insulin pump'. ...
    limit : int
        Max recalls to return, 1-100. Default 20.
    offset : int
        Records to skip, 0-25000. Use metadata.next_offset while metadata.has_more is...
    newest_first : bool
        Sort by date initiated, newest first. Default false: openFDA's own order, whi...
    code_info_characters : int
        Characters of code_info (affected models, lots, serial numbers) to return per...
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
            "query": query,
            "limit": limit,
            "offset": offset,
            "newest_first": newest_first,
            "code_info_characters": code_info_characters,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenFDADevice_search_recalls",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenFDADevice_search_recalls"]
