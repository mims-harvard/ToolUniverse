"""
UNICEF_list_dataflows

List datasets (dataflows) in the UNICEF Data Warehouse SDMX API (https://sdmx.data.unicef.org), t...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def UNICEF_list_dataflows(
    keyword: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List datasets (dataflows) in the UNICEF Data Warehouse SDMX API (https://sdmx.data.unicef.org), t...

    Parameters
    ----------
    keyword : str
        Optional case-insensitive substring to filter datasets by name or id. Example...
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
    _args = {k: v for k, v in {"keyword": keyword}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "UNICEF_list_dataflows",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["UNICEF_list_dataflows"]
