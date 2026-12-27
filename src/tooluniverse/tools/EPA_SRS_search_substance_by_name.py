"""
EPA_SRS_search_substance_by_name

Search the US EPA Substance Registry Services (SRS) by chemical name or synonym. Returns full EPA...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def EPA_SRS_search_substance_by_name(
    name: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search the US EPA Substance Registry Services (SRS) by chemical name or synonym. Returns full EPA...

    Parameters
    ----------
    name : str
        Chemical name or synonym, e.g. 'atrazine'.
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
    _args = {k: v for k, v in {"name": name}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "EPA_SRS_search_substance_by_name",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["EPA_SRS_search_substance_by_name"]
