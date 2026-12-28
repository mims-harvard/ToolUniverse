"""
SunriseSunset_get_times

Get sunrise, sunset, solar noon, twilight, golden/blue hour, solar position and moon times for an...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def SunriseSunset_get_times(
    lat: float,
    lng: float,
    date: Optional[str] = None,
    tz: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get sunrise, sunset, solar noon, twilight, golden/blue hour, solar position and moon times for an...

    Parameters
    ----------
    lat : float
        Latitude in decimal degrees (-90 to 90). Examples: 40.7128 (New York), 51.507...
    lng : float
        Longitude in decimal degrees (-180 to 180). Examples: -74.0060 (New York), -0...
    date : str
        Date in YYYY-MM-DD format, or 'today'/'tomorrow'. Default: today at the locat...
    tz : str
        IANA time zone name for the returned times, e.g. 'Europe/Madrid' or 'America/...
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
        for k, v in {"lat": lat, "lng": lng, "date": date, "tz": tz}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "SunriseSunset_get_times",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["SunriseSunset_get_times"]
