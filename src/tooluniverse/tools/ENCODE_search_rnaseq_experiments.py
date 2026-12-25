"""
ENCODE_search_rnaseq_experiments

Search ENCODE RNA-seq experiments by biosample (cell type or tissue), organism, and assay type (t...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ENCODE_search_rnaseq_experiments(
    biosample_term_name: Optional[str] = None,
    biosample: Optional[str] = None,
    cell_type: Optional[str] = None,
    tissue: Optional[str] = None,
    organism: Optional[str | int] = "Homo sapiens",
    assay_type: Optional[str] = "total RNA-seq",
    limit: Optional[int] = 25,
    organ: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search ENCODE RNA-seq experiments by biosample (cell type or tissue), organism, and assay type (t...

    Parameters
    ----------
    biosample_term_name : str
        Biosample name from ENCODE ontology (e.g., 'K562', 'HepG2', 'GM12878', 'liver...
    biosample : str
        Alias for biosample_term_name. Cell type or tissue (e.g., 'K562', 'liver').
    cell_type : str
        Alias for biosample_term_name. Cell type (e.g., 'K562', 'HepG2', 'GM12878').
    tissue : str
        Alias for biosample_term_name. Tissue type (e.g., 'liver', 'heart').
    organism : str | int
        Organism scientific name (e.g., 'Homo sapiens', 'Mus musculus'). Common name ...
    assay_type : str
        RNA-seq assay type: 'total RNA-seq' (default, all RNA), 'polyA plus RNA-seq' ...
    limit : int
        Maximum number of results to return (1-100).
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
            "biosample_term_name": biosample_term_name,
            "biosample": biosample,
            "cell_type": cell_type,
            "tissue": tissue,
            "organism": organism,
            "assay_type": assay_type,
            "limit": limit,
            "organ": organ,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ENCODE_search_rnaseq_experiments",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ENCODE_search_rnaseq_experiments"]
