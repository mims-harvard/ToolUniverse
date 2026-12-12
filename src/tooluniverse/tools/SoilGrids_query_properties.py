"""
SoilGrids_query_properties

Get predicted soil physico-chemical properties at a point (lon/lat) from ISRIC SoilGrids v2.0, a ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def SoilGrids_query_properties(
    operation: str,
    lon: float,
    lat: float,
    properties: Optional[list[str] | str] = None,
    depths: Optional[list[str] | str] = None,
    values: Optional[list[str] | str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get predicted soil physico-chemical properties at a point (lon/lat) from ISRIC SoilGrids v2.0, a ...

    Parameters
    ----------
    operation : str
        Operation (fixed: properties).
    lon : float
        Longitude in decimal degrees (-180 to 180), e.g. -93.6.
    lat : float
        Latitude in decimal degrees (-90 to 90), e.g. 42.0.
    properties : list[str] | str
        Soil properties to request. Default: bdod,cec,cfvo,clay,nitrogen,phh2o,sand,s...
    depths : list[str] | str
        Depth intervals. Default all 6: 0-5cm,5-15cm,15-30cm,30-60cm,60-100cm,100-200cm.
    values : list[str] | str
        Statistics per layer. Default 'mean'. Options: mean,Q0.05,Q0.5,Q0.95,uncertai...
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
            "properties": properties,
            "depths": depths,
            "values": values,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "SoilGrids_query_properties",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["SoilGrids_query_properties"]
