"""
UNICEF_get_data

Retrieve observation rows for a UNICEF Data Warehouse dataflow as clean labelled records (code AN...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def UNICEF_get_data(
    dataflow_id: str,
    key: Optional[str] = None,
    start_year: Optional[int] = None,
    end_year: Optional[int] = None,
    top: Optional[int] = 1000,
    version: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve observation rows for a UNICEF Data Warehouse dataflow as clean labelled records (code AN...

    Parameters
    ----------
    dataflow_id : str
        Dataflow id from UNICEF_list_dataflows, e.g. 'CME' (child mortality), 'NUTRIT...
    key : str
        Dot-separated positional dimension key (order from UNICEF_get_dimensions). Ex...
    start_year : int
        Earliest year to include (SDMX startPeriod). Example: 2015.
    end_year : int
        Latest year to include (SDMX endPeriod). Example: 2020.
    top : int
        Maximum observation rows to return (default 1000, max 10000). When truncated=...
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
        for k, v in {
            "dataflow_id": dataflow_id,
            "key": key,
            "start_year": start_year,
            "end_year": end_year,
            "top": top,
            "version": version,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "UNICEF_get_data",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["UNICEF_get_data"]
