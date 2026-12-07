"""
GlobalNames_data_sources

List the taxonomic data sources indexed by the Global Names Verifier (more than 100 checklists in...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def GlobalNames_data_sources(
    query: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    List the taxonomic data sources indexed by the Global Names Verifier (more than 100 checklists in...

    Parameters
    ----------
    query : str
        Optional case-insensitive substring to filter source titles. Examples: 'GBIF'...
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
    _args = {k: v for k, v in {"query": query}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "GlobalNames_data_sources",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["GlobalNames_data_sources"]
