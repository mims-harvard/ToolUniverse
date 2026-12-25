"""
ENCODE_search_annotations

Search ENCODE annotations including candidate cis-Regulatory Elements (cCREs), chromatin states, ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ENCODE_search_annotations(
    annotation_type: Optional[str] = "candidate Cis-Regulatory Elements",
    biosample_term_name: Optional[str] = None,
    organism: Optional[str | int] = "Homo sapiens",
    assembly: Optional[str] = None,
    limit: Optional[int] = 25,
    organ: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search ENCODE annotations including candidate cis-Regulatory Elements (cCREs), chromatin states, ...

    Parameters
    ----------
    annotation_type : str
        Annotation type filter. Options: 'candidate Cis-Regulatory Elements' (cCREs),...
    biosample_term_name : str
        Biosample filter (e.g., 'K562', 'HepG2'). Leave empty for all.
    organism : str | int
        Organism scientific name. Common name ('human'), scientific name ('Homo sapie...
    assembly : str
        Genome assembly ('GRCh38', 'hg19', 'mm10'). Default: GRCh38 for Homo sapiens,...
    limit : int
        Maximum number of results.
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
            "annotation_type": annotation_type,
            "biosample_term_name": biosample_term_name,
            "organism": organism,
            "assembly": assembly,
            "limit": limit,
            "organ": organ,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ENCODE_search_annotations",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ENCODE_search_annotations"]
