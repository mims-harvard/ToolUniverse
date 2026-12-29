"""
NASA_DONKI_get_solar_energetic_particles

Search NASA DONKI for Solar Energetic Particle (SEP) events. SEPs are high-energy particles (prot...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def NASA_DONKI_get_solar_energetic_particles(
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search NASA DONKI for Solar Energetic Particle (SEP) events. SEPs are high-energy particles (prot...

    Parameters
    ----------
    startDate : str
        Start date in YYYY-MM-DD format (e.g., '2024-01-01'). Defaults to 30 days bef...
    endDate : str
        End date in YYYY-MM-DD format (e.g., '2024-06-30'). Defaults to today. The ra...
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    list[Any] | dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {"startDate": startDate, "endDate": endDate}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "NASA_DONKI_get_solar_energetic_particles",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["NASA_DONKI_get_solar_energetic_particles"]
