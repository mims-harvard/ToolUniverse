"""
OpenNIH_rank_institutions

Rank institutions within competitive Research Project Grant (RPG) research and return entity IDs ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenNIH_rank_institutions(
    fiscal_year_start: Optional[int] = None,
    fiscal_year_end: Optional[int] = None,
    ic: Optional[str] = None,
    sort_by: Optional[str] = "composite",
    limit: Optional[int] = 20,
    offset: Optional[int] = 0,
    institution: Optional[str] = None,
    institution_ids: Optional[list[str]] = None,
    combine_families: Optional[bool] = False,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Rank institutions within competitive Research Project Grant (RPG) research and return entity IDs ...

    Parameters
    ----------
    fiscal_year_start : int
        First NIH fiscal year of the window (inclusive, 1985-2100); must not exceed f...
    fiscal_year_end : int
        Last NIH fiscal year of the window (inclusive, 1985-2100); must not be below ...
    ic : str
        NIH Institute/Center abbreviation, code, or name. Prefer an exact abbreviation.
    sort_by : str
        Ranking objective. Use funding_scale for 'top-funded'; composite is a weighte...
    limit : int
        Maximum number of rows to return (1-50, default 20).
    offset : int
        Zero-based row offset for paging, capped at 100000.
    institution : str
        Case-insensitive substring over organization names. Filters the rows while ke...
    institution_ids : list[str]
        Up to four entity IDs taken from ranked rows, to compare those institutions d...
    combine_families : bool
        Group institutions with similar names in the same state into one family and r...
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
            "sort_by": sort_by,
            "limit": limit,
            "offset": offset,
            "institution": institution,
            "institution_ids": institution_ids,
            "combine_families": combine_families,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenNIH_rank_institutions",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenNIH_rank_institutions"]
