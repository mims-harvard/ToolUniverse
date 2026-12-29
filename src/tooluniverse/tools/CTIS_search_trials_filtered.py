"""
CTIS_search_trials_filtered

Structured (filtered) search of the EU Clinical Trials Information System (CTIS) — the European c...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CTIS_search_trials_filtered(
    query: Optional[str] = None,
    medical_condition: Optional[str] = None,
    status: Optional[list[Any] | int | str] = None,
    trial_phase_code: Optional[list[str] | str] = None,
    age_group_code: Optional[list[Any] | int | str] = None,
    gender_code: Optional[list[Any] | int | str] = None,
    therapeutic_area: Optional[list[Any] | int | str] = None,
    has_study_results: Optional[bool] = None,
    sponsor: Optional[str] = None,
    sponsor_type_code: Optional[list[str] | str] = None,
    country: Optional[list[Any] | int | str] = None,
    msc: Optional[list[Any] | int | str] = None,
    trial_region_code: Optional[list[Any] | int | str] = None,
    sort_by: Optional[str] = None,
    limit: Optional[int] = None,
    page: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Structured (filtered) search of the EU Clinical Trials Information System (CTIS) — the European c...

    Parameters
    ----------
    query : str
        Optional free-text term applied as CTIS 'containAll' (e.g. 'cancer', 'pembrol...
    medical_condition : str
        Medical condition / indication filter, e.g. 'breast cancer', 'leukemia'.
    status : list[Any] | int | str
        CTIS numeric trial status code(s) -- NOT free text. Accepts a single code or ...
    trial_phase_code : list[str] | str
        Trial phase code(s) as strings, e.g. ['3'] for Phase III. Accepts a single va...
    age_group_code : list[Any] | int | str
        Age group of participants: 1='In Utero', 2='0-17 years', 3='18-64 years', 4='...
    gender_code : list[Any] | int | str
        Gender of participants: 1=Male, 2=Female (the name 'Male' or 'Female' is also...
    therapeutic_area : list[Any] | int | str
        Therapeutic area, as the CTIS code 1-58 or as the MeSH bracket code in its la...
    has_study_results : bool
        If true, return only trials that have posted study results.
    sponsor : str
        Sponsor name filter, e.g. 'Pfizer'.
    sponsor_type_code : list[str] | str
        Sponsor type code(s). Accepts a single value or a list.
    country : list[Any] | int | str
        Member State Concerned: an EEA country, given as its ISO 3166-1 numeric code ...
    msc : list[Any] | int | str
        Member State Concerned: an EEA country, given as its ISO 3166-1 numeric code ...
    trial_region_code : list[Any] | int | str
        Trial region: 1='EEA only', 2='Non-EEA only', 3='In both EEA and non-EEA' (th...
    sort_by : str
        Optional CTIS sort key (e.g. by decision date).
    limit : int
        Results per page, 1-100. Defaults to 10; invalid values are rejected rather t...
    page : int
        One-based CTIS page number. Defaults to 1; use metadata.next_page while metad...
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
        for k, v in {
            "query": query,
            "medical_condition": medical_condition,
            "status": status,
            "trial_phase_code": trial_phase_code,
            "age_group_code": age_group_code,
            "gender_code": gender_code,
            "therapeutic_area": therapeutic_area,
            "has_study_results": has_study_results,
            "sponsor": sponsor,
            "sponsor_type_code": sponsor_type_code,
            "country": country,
            "msc": msc,
            "trial_region_code": trial_region_code,
            "sort_by": sort_by,
            "limit": limit,
            "page": page,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CTIS_search_trials_filtered",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CTIS_search_trials_filtered"]
