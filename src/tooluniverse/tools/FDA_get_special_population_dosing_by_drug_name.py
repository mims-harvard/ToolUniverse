"""
FDA_get_special_population_dosing_by_drug_name

Retrieve FDA drug-label dosing together with pediatric, geriatric, specific-population (renal/hep...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def FDA_get_special_population_dosing_by_drug_name(
    drug_name: str,
    route: Optional[str] = None,
    limit: Optional[int] = None,
    skip: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve FDA drug-label dosing together with pediatric, geriatric, specific-population (renal/hep...

    Parameters
    ----------
    drug_name : str
        The generic or brand name of the drug (e.g., 'vancomycin', 'gentamicin', 'met...
    route : str
        Optional route of administration (e.g., ORAL, INTRAVENOUS, INTRAMUSCULAR, TOP...
    limit : int
        Optional max number of records to return (omit to use single-ingredient route...
    skip : int
        Optional number of records to skip for paging.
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
            "drug_name": drug_name,
            "route": route,
            "limit": limit,
            "skip": skip,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "FDA_get_special_population_dosing_by_drug_name",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["FDA_get_special_population_dosing_by_drug_name"]
