"""
ENCODE_search_chromatin_accessibility

Search ENCODE chromatin accessibility experiments (ATAC-seq and DNase-seq). ATAC-seq and DNase-se...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ENCODE_search_chromatin_accessibility(
    assay_type: Optional[str] = "ATAC-seq",
    biosample_term_name: Optional[str] = None,
    organism: Optional[str | int] = "Homo sapiens",
    limit: Optional[int] = 25,
    organ: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search ENCODE chromatin accessibility experiments (ATAC-seq and DNase-seq). ATAC-seq and DNase-se...

    Parameters
    ----------
    assay_type : str
        Chromatin accessibility assay: 'ATAC-seq' (Assay for Transposase-Accessible C...
    biosample_term_name : str
        Biosample name filter (e.g., 'K562', 'GM12878', 'liver'). Leave empty for all.
    organism : str | int
        Organism scientific name. Common name ('human'), scientific name ('Homo sapie...
    limit : int
        Maximum number of results to return.
    organ : str
        Organ or tissue system as ENCODE groups biosamples (e.g. 'brain', 'liver', 'h...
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
            "assay_type": assay_type,
            "biosample_term_name": biosample_term_name,
            "organism": organism,
            "limit": limit,
            "organ": organ,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ENCODE_search_chromatin_accessibility",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ENCODE_search_chromatin_accessibility"]
