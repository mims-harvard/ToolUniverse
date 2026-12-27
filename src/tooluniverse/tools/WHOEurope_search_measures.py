"""
WHOEurope_search_measures

Search the measures (health indicators) of the WHO/Europe Data Warehouse by words of their name o...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def WHOEurope_search_measures(
    query: str,
    data_set: Optional[str] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search the measures (health indicators) of the WHO/Europe Data Warehouse by words of their name o...

    Parameters
    ----------
    query : str
        Words from the measure name, e.g. 'cerebrovascular deaths', or a measure code...
    data_set : str
        Code of the data set to search in, e.g. 'HFAMDB' (deaths and death rates by c...
    limit : int
        Measures to return (default 20, at most 100).
    offset : int
        Matching measures to skip, for paging (metadata.next_offset).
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
            "data_set": data_set,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "WHOEurope_search_measures",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["WHOEurope_search_measures"]
