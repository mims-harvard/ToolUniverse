"""
BioGRID_get_ptms

Retrieve post-translational-modification interaction records for proteins from BioGRID with recov...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def BioGRID_get_ptms(
    gene_names: list[str],
    organism: Optional[int | str] = "9606",
    ptm_type: Optional[list[str]] = None,
    residue: Optional[str] = None,
    include_enzymes: Optional[bool] = True,
    include_evidence: Optional[bool] = True,
    limit: Optional[int] = 500,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> Any:
    """
    Retrieve post-translational-modification interaction records for proteins from BioGRID with recov...

    Parameters
    ----------
    gene_names : list[str]
        List of gene names to query for PTMs (e.g., ['TP53', 'AKT1', 'EGFR', 'ERK1'])...
    organism : int | str
        NCBI taxonomy ID (e.g., '9606' for human, '10090' for mouse). Default: 9606. ...
    ptm_type : list[str]
        Filter by PTM types (e.g., ['Phosphorylation', 'Ubiquitination', 'Acetylation...
    residue : str
        Filter by specific amino acid residue (e.g., 'S' for serine, 'T' for threonin...
    include_enzymes : bool
        Include information about enzymes responsible for the PTM (kinases, ligases, ...
    include_evidence : bool
        Include experimental evidence and publication details. Default: true
    limit : int
        Maximum upstream PTM interaction records on this page (default: 500, max: 9999).
    offset : int
        Zero-based BioGRID upstream record offset. Continue with metadata.next_offset.
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    Any
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {
            "gene_names": gene_names,
            "organism": organism,
            "ptm_type": ptm_type,
            "residue": residue,
            "include_enzymes": include_enzymes,
            "include_evidence": include_evidence,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "BioGRID_get_ptms",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["BioGRID_get_ptms"]
