"""
Medicare_get_partd_drug_spending

Get annual Medicare Part D (outpatient prescription) spending by drug from the CMS 'Spending by D...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Medicare_get_partd_drug_spending(
    drug: str,
    program: Optional[str] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get annual Medicare Part D (outpatient prescription) spending by drug from the CMS 'Spending by D...

    Parameters
    ----------
    drug : str
        Brand or generic drug name to search (keyword across name fields), e.g. 'Eliq...
    program : str
        Spending program: 'part_d' (default), 'part_b', or 'medicaid'. Normally leave...
    limit : int
        Maximum records to return (1-100). Default 20.
    offset : int
        Zero-based record offset for pagination. Default 0. One keyword can match far...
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
            "drug": drug,
            "program": program,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Medicare_get_partd_drug_spending",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Medicare_get_partd_drug_spending"]
