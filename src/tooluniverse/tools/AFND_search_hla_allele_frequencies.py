"""
AFND_search_hla_allele_frequencies

Search HLA classical allele frequencies across worldwide populations from the Allele Frequency Ne...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def AFND_search_hla_allele_frequencies(
    allele: Optional[str] = None,
    locus: Optional[str] = None,
    country: Optional[str] = None,
    geographicalRegion: Optional[str] = None,
    ethnicity: Optional[str] = None,
    populationStandard: Optional[str] = None,
    showFrequencies: Optional[str] = None,
    dataset: Optional[str] = None,
    typeStudy: Optional[str] = None,
    sortBy: Optional[str] = None,
    size: Optional[int] = None,
    currentPage: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search HLA classical allele frequencies across worldwide populations from the Allele Frequency Ne...

    Parameters
    ----------
    allele : str
        HLA allele name at any resolution, e.g. 'A*01:01', 'B*07', 'DRB1*15:01'. Alte...
    locus : str
        HLA locus, e.g. 'A', 'B', 'C', 'DRB1', 'DQB1', 'DPB1'.
    country : str
        Country name, e.g. 'Albania', 'Japan', 'United Kingdom'.
    geographicalRegion : str
        Geographical region, e.g. 'Europe', 'Asia', 'Australia', 'North America'.
    ethnicity : str
        Ethnic group, e.g. 'Caucasian', 'Amerindian', 'Black'.
    populationStandard : str
        Population data-quality standard filter: 'goldOnly' or 'goldAndSilver'.
    showFrequencies : str
        Restrict to populations with positive ('positives') or zero/absent ('negative...
    dataset : str
        Source of data, e.g. 'Literature', 'Proceedings of IHWs', 'Unpublished'.
    typeStudy : str
        Type of study, e.g. 'Anthropology Study', 'Blood Donor', 'Bone Marrow Registry'.
    sortBy : str
        Sort order for results.
    size : int
        Records per page (1-500, default 50).
    currentPage : int
        1-indexed page number (default 1). Use with totalPages to page through results.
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
            "allele": allele,
            "locus": locus,
            "country": country,
            "geographicalRegion": geographicalRegion,
            "ethnicity": ethnicity,
            "populationStandard": populationStandard,
            "showFrequencies": showFrequencies,
            "dataset": dataset,
            "typeStudy": typeStudy,
            "sortBy": sortBy,
            "size": size,
            "currentPage": currentPage,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "AFND_search_hla_allele_frequencies",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["AFND_search_hla_allele_frequencies"]
