"""
AIRR_search_repertoires

Search immune receptor repertoire (study/subject/sample) metadata in a public AIRR Data Commons r...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def AIRR_search_repertoires(
    repository: Optional[str] = None,
    species: Optional[str | int] = None,
    disease: Optional[str] = None,
    study_id: Optional[str] = None,
    study_title_contains: Optional[str] = None,
    filters: Optional[dict[str, Any]] = None,
    size: Optional[int] = None,
    from_: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search immune receptor repertoire (study/subject/sample) metadata in a public AIRR Data Commons r...

    Parameters
    ----------
    repository : str
        ADC repository: 'ireceptor' (iReceptor Public Archive, default) or 'vdjserver...
    species : str | int
        Restrict to this organism (exact match on subject.species.label). Common name...
    disease : str
        Diagnosis label, AIRR field subject.diagnosis.disease_diagnosis.label (e.g. '...
    study_id : str
        Study accession, AIRR field study.study_id (e.g. a BioProject 'PRJNA606979')....
    study_title_contains : str
        Case-insensitive substring match against study.study_title.
    filters : dict[str, Any]
        Raw AIRR filters object (overrides the convenience filters above when supplie...
    size : int
        Maximum repertoires to return (1-1000, default 10).
    from_ : int
        Zero-based offset for pagination (default 0).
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
            "repository": repository,
            "species": species,
            "disease": disease,
            "study_id": study_id,
            "study_title_contains": study_title_contains,
            "filters": filters,
            "size": size,
            "from": from_,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "AIRR_search_repertoires",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["AIRR_search_repertoires"]
