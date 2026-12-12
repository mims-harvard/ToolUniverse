"""
EPA_GHGRP_search_facilities

Find US facilities in the EPA Greenhouse Gas Reporting Program (GHGRP) via the keyless Envirofact...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def EPA_GHGRP_search_facilities(
    state: Optional[str] = None,
    facility_name_contains: Optional[str] = None,
    year: Optional[int] = None,
    zip_code: Optional[str] = None,
    naics_code: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Find US facilities in the EPA Greenhouse Gas Reporting Program (GHGRP) via the keyless Envirofact...

    Parameters
    ----------
    state : str
        2-letter US state/territory code (e.g. 'CA', 'TX', 'IL').
    facility_name_contains : str
        Case-insensitive substring of the facility name (e.g. 'UNIVERSITY', 'REFINERY').
    year : int
        Reporting year (GHGRP data spans 2010-2023). Filter by year to get one row pe...
    zip_code : str
        5-digit US ZIP code (e.g. '60607').
    naics_code : str
        NAICS industry code (e.g. '221112' for fossil-fuel electric power generation).
    limit : int
        Max facilities to return, 1-500 (default 50).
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
            "state": state,
            "facility_name_contains": facility_name_contains,
            "year": year,
            "zip_code": zip_code,
            "naics_code": naics_code,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "EPA_GHGRP_search_facilities",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["EPA_GHGRP_search_facilities"]
