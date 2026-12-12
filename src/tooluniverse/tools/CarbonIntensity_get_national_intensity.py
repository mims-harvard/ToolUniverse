"""
CarbonIntensity_get_national_intensity

Get the carbon intensity (gCO2/kWh) of the Great Britain electricity grid from the National Grid ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CarbonIntensity_get_national_intensity(
    date: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the carbon intensity (gCO2/kWh) of the Great Britain electricity grid from the National Grid ...

    Parameters
    ----------
    date : str
        A single UTC day, YYYY-MM-DD (e.g. '2024-06-01'). Returns that day's 48 half-...
    start : str
        Range start, ISO 8601 UTC 'YYYY-MM-DDTHH:MMZ' (e.g. '2024-06-01T00:00Z'); a b...
    end : str
        Range end, ISO 8601 UTC (e.g. '2024-06-02T00:00Z'). The range is capped at 14...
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
        for k, v in {"date": date, "start": start, "end": end}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CarbonIntensity_get_national_intensity",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CarbonIntensity_get_national_intensity"]
