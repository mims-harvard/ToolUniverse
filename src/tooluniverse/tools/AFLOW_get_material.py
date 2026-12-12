"""
AFLOW_get_material

Fetch the complete AFLOW entry record for one computed material, identified by its aurl or auid (...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def AFLOW_get_material(
    aurl: Optional[str] = None,
    auid: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Fetch the complete AFLOW entry record for one computed material, identified by its aurl or auid (...

    Parameters
    ----------
    aurl : str
        AFLOW entry locator from a search row, e.g. 'aflowlib.duke.edu:AFLOWDATA/LIB2...
    auid : str
        AFLOW unique id, e.g. 'aflow:0055b12545854928' (bare 16-hex also accepted). R...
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
    _args = {k: v for k, v in {"aurl": aurl, "auid": auid}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "AFLOW_get_material",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["AFLOW_get_material"]
