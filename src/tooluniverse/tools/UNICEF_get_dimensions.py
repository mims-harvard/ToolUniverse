"""
UNICEF_get_dimensions

Return the ordered key dimensions of a UNICEF Data Warehouse dataflow and the dimension codes act...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def UNICEF_get_dimensions(
    dataflow_id: str,
    version: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Return the ordered key dimensions of a UNICEF Data Warehouse dataflow and the dimension codes act...

    Parameters
    ----------
    dataflow_id : str
        Dataflow id from UNICEF_list_dataflows. Examples: 'CME' (child mortality), 'N...
    version : str
        Dataflow version (default '1.0').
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
    _args = {
        k: v
        for k, v in {"dataflow_id": dataflow_id, "version": version}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "UNICEF_get_dimensions",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["UNICEF_get_dimensions"]
