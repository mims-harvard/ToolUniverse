"""
EMA_get_medicine_details

Get the complete European Medicines Agency (EMA) EPAR regulatory record for a centrally authorise...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def EMA_get_medicine_details(
    operation: Optional[str] = "get_details",
    ema_product_number: Optional[str] = None,
    medicine_name: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the complete European Medicines Agency (EMA) EPAR regulatory record for a centrally authorise...

    Parameters
    ----------
    operation : str
        Operation name (fixed: 'get_details').
    ema_product_number : str
        Official EMA product number (e.g., 'EMEA/H/C/002148'). Mutually exclusive wit...
    medicine_name : str
        Medicine brand name or active substance/INN (e.g., 'Eliquis', 'Tryngolza', 'a...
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
            "operation": operation,
            "ema_product_number": ema_product_number,
            "medicine_name": medicine_name,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "EMA_get_medicine_details",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["EMA_get_medicine_details"]
