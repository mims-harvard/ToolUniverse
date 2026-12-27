"""
AIRR_count_repertoires

Count repertoires grouped by any AIRR field (facet) in a public AIRR Data Commons repository, opt...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def AIRR_count_repertoires(
    facet: str,
    repository: Optional[str] = None,
    species: Optional[str | int] = None,
    disease: Optional[str] = None,
    study_id: Optional[str] = None,
    study_title_contains: Optional[str] = None,
    filters: Optional[dict[str, Any]] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Count repertoires grouped by any AIRR field (facet) in a public AIRR Data Commons repository, opt...

    Parameters
    ----------
    facet : str
        AIRR field to group counts by, e.g. 'study.study_id', 'subject.species.label'...
    repository : str
        ADC repository: 'ireceptor' (default) or 'vdjserver'.
    species : str | int
        Restrict to this organism. Common name ('human'), scientific name ('Homo sapi...
    disease : str
        Restrict to this diagnosis label (subject.diagnosis.disease_diagnosis.label).
    study_id : str
        Restrict to this study.study_id.
    study_title_contains : str
        Restrict to studies whose study.study_title contains this substring.
    filters : dict[str, Any]
        Raw AIRR filters object (overrides the convenience filters above when supplied).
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
            "facet": facet,
            "repository": repository,
            "species": species,
            "disease": disease,
            "study_id": study_id,
            "study_title_contains": study_title_contains,
            "filters": filters,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "AIRR_count_repertoires",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["AIRR_count_repertoires"]
