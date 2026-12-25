"""
OpenTargets_get_publications_by_drug_chemblId

Retrieve publications related to a drug chemblId, including PubMed IDs and publication dates. Pub...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenTargets_get_publications_by_drug_chemblId(
    entityId: str,
    additionalIds: Optional[list[str]] = None,
    startYear: Optional[int] = None,
    startMonth: Optional[int] = None,
    endYear: Optional[int] = None,
    endMonth: Optional[int] = None,
    cursor: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve publications related to a drug chemblId, including PubMed IDs and publication dates. Pub...

    Parameters
    ----------
    entityId : str
        The ID of the entity (chemblId).
    additionalIds : list[str]
        List of additional IDs to include in the search.
    startYear : int
        Year at the lower end of the filter.
    startMonth : int
        Month at the lower end of the filter.
    endYear : int
        Year at the higher end of the filter.
    endMonth : int
        Month at the higher end of the filter.
    cursor : str
        Continue after a previous page: pass the `cursor` value that page returned, w...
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
            "entityId": entityId,
            "additionalIds": additionalIds,
            "startYear": startYear,
            "startMonth": startMonth,
            "endYear": endYear,
            "endMonth": endMonth,
            "cursor": cursor,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenTargets_get_publications_by_drug_chemblId",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenTargets_get_publications_by_drug_chemblId"]
