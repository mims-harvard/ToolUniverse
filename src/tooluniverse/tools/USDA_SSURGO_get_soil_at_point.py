"""
USDA_SSURGO_get_soil_at_point

Get survey-grade US soil information at a point (lon/lat) from USDA Soil Data Access (SSURGO), th...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def USDA_SSURGO_get_soil_at_point(
    lon: float,
    lat: float,
    max_components: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get survey-grade US soil information at a point (lon/lat) from USDA Soil Data Access (SSURGO), th...

    Parameters
    ----------
    lon : float
        Longitude in decimal degrees (-180 to 180), e.g. -93.6.
    lat : float
        Latitude in decimal degrees (-90 to 90), e.g. 42.0.
    max_components : int
        Maximum map-unit components to return, ordered by comppct_r descending (1-50)...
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
        for k, v in {"lon": lon, "lat": lat, "max_components": max_components}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "USDA_SSURGO_get_soil_at_point",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["USDA_SSURGO_get_soil_at_point"]
