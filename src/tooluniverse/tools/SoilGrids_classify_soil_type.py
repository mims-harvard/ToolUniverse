"""
SoilGrids_classify_soil_type

Get the predicted soil type at a point (lon/lat) from ISRIC SoilGrids v2.0, classified by the IUS...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def SoilGrids_classify_soil_type(
    operation: str,
    lon: float,
    lat: float,
    number_classes: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the predicted soil type at a point (lon/lat) from ISRIC SoilGrids v2.0, classified by the IUS...

    Parameters
    ----------
    operation : str
        Operation (fixed: classification).
    lon : float
        Longitude in decimal degrees (-180 to 180), e.g. -93.6.
    lat : float
        Latitude in decimal degrees (-90 to 90), e.g. 42.0.
    number_classes : int
        Number of top WRB classes to return in the probability distribution (0-30). D...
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
            "lon": lon,
            "lat": lat,
            "number_classes": number_classes,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "SoilGrids_classify_soil_type",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["SoilGrids_classify_soil_type"]
