"""
PharmGKB_get_dosing_guidelines

Get pharmacogenetic dosing guidelines (CPIC, DPWG, AHA, AusNZ, RNPGx) from PharmGKB, either by gu...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PharmGKB_get_dosing_guidelines(
    guideline_id: Optional[str] = None,
    gene: Optional[str] = None,
    gene_symbol: Optional[str] = None,
    gene_id: Optional[str] = None,
    source: Optional[str] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Get pharmacogenetic dosing guidelines (CPIC, DPWG, AHA, AusNZ, RNPGx) from PharmGKB, either by gu...

    Parameters
    ----------
    guideline_id : str
        PharmGKB ClinPGx guideline ID from CPIC_list_guidelines 'clinpgxid' field (e....
    gene : str
        Gene symbol (e.g., 'CYP2D6'). Lists every guideline annotation covering that ...
    gene_symbol : str
        Alias for gene.
    gene_id : str
        PharmGKB Gene Accession ID (e.g., 'PA124' for CYP2C19). Lists every guideline...
    source : str
        For a gene listing: keep only one body's guidelines. CPIC, DPWG, AHA, AusNZ a...
    limit : int
        For a gene listing: how many guideline annotations to return, 1-50. Default 5...
    offset : int
        For a gene listing: how many annotations to skip. Default 0. Use metadata.nex...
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
            "guideline_id": guideline_id,
            "gene": gene,
            "gene_symbol": gene_symbol,
            "gene_id": gene_id,
            "source": source,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PharmGKB_get_dosing_guidelines",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PharmGKB_get_dosing_guidelines"]
