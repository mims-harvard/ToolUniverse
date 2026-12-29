"""
OpenNIH_institution_concentration

Measure concentration of competitive Research Project Grant (RPG) funding across institutions usi...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenNIH_institution_concentration(
    fiscal_year_start: Optional[int] = None,
    fiscal_year_end: Optional[int] = None,
    ic: Optional[str] = None,
    combine_families: Optional[bool] = False,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Measure concentration of competitive Research Project Grant (RPG) funding across institutions usi...

    Parameters
    ----------
    fiscal_year_start : int
        First NIH fiscal year of the window (inclusive, 1985-2100); must not exceed f...
    fiscal_year_end : int
        Last NIH fiscal year of the window (inclusive, 1985-2100); must not be below ...
    ic : str
        Narrow the scope to one NIH Institute/Center. An abbreviation such as NCI or ...
    combine_families : bool
        Group institutions with similar names in the same state into one family befor...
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
            "fiscal_year_start": fiscal_year_start,
            "fiscal_year_end": fiscal_year_end,
            "ic": ic,
            "combine_families": combine_families,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenNIH_institution_concentration",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenNIH_institution_concentration"]
