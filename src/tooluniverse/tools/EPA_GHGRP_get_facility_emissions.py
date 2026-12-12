"""
EPA_GHGRP_get_facility_emissions

Get greenhouse gas emissions reported by one US GHGRP facility from the keyless EPA Envirofacts s...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def EPA_GHGRP_get_facility_emissions(
    facility_id: str | int,
    year: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get greenhouse gas emissions reported by one US GHGRP facility from the keyless EPA Envirofacts s...

    Parameters
    ----------
    facility_id : str | int
        GHGRP facility id, numeric (e.g. 1004756). Obtain it from EPA_GHGRP_search_fa...
    year : int
        Reporting year to restrict to (GHGRP data spans 2010-2023). Omit to return al...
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
        for k, v in {"facility_id": facility_id, "year": year}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "EPA_GHGRP_get_facility_emissions",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["EPA_GHGRP_get_facility_emissions"]
