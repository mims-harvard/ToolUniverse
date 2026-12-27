"""
OpenFDADevice_search_adverse_events

Search openFDA's MAUDE database of medical device adverse event reports by device generic or bran...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenFDADevice_search_adverse_events(
    device_name: str,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    newest_first: Optional[bool] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search openFDA's MAUDE database of medical device adverse event reports by device generic or bran...

    Parameters
    ----------
    device_name : str
        Device generic or brand name, e.g. 'pacemaker', 'insulin pump', 'Omnipod'. Al...
    limit : int
        Max reports to return, 1-100. Default 20.
    offset : int
        Records to skip, 0-25000. Use metadata.next_offset while metadata.has_more is...
    newest_first : bool
        Sort by date received, newest first. Default false: openFDA's own order, whic...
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
            "device_name": device_name,
            "limit": limit,
            "offset": offset,
            "newest_first": newest_first,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenFDADevice_search_adverse_events",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenFDADevice_search_adverse_events"]
