"""
health_disparities_get_svi_info

Get the CDC/ATSDR Social Vulnerability Index (SVI) data file for a release year and row level. SV...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def health_disparities_get_svi_info(
    year: Optional[int] = None,
    geography: Optional[str] = "county",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the CDC/ATSDR Social Vulnerability Index (SVI) data file for a release year and row level. SV...

    Parameters
    ----------
    year : int
        SVI release year: 2000, 2010, 2014, 2016, 2018, 2020 or 2022. SVI is not rele...
    geography : str
        Row level of the file: 'county' for the county file, 'tract' for the census-t...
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
        k: v for k, v in {"year": year, "geography": geography}.items() if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "health_disparities_get_svi_info",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["health_disparities_get_svi_info"]
