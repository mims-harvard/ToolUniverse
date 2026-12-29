"""
NCBI_AMR_reference_gene_lookup

Look up curated genes in the NCBI AMRFinderPlus Reference Gene Catalog (the reference database be...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def NCBI_AMR_reference_gene_lookup(
    operation: Optional[str] = None,
    query: Optional[str] = None,
    allele: Optional[str] = None,
    gene_family: Optional[str] = None,
    element_type: Optional[str] = None,
    drug_class: Optional[str] = None,
    limit: Optional[int] = None,
    start: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Look up curated genes in the NCBI AMRFinderPlus Reference Gene Catalog (the reference database be...

    Parameters
    ----------
    operation : str
        Operation selector (fixed).
    query : str
        Free-text search over allele/gene family/product name (e.g. 'colistin', 'carb...
    allele : str
        Allele symbol, case-insensitive, e.g. 'blaNDM-1', 'mcr-1.1'.
    gene_family : str
        Gene family to return all alleles for, case-insensitive, e.g. 'blaNDM', 'blaK...
    element_type : str
        Element type: AMR, STRESS or VIRULENCE (case-insensitive).
    drug_class : str
        Drug class, e.g. 'BETA-LACTAM', 'QUINOLONE', 'COLISTIN' (case-insensitive).
    limit : int
        Max records to return, 1-200 (default 20).
    start : int
        Zero-based offset into the result set for pagination (default 0).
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
            "operation": operation,
            "query": query,
            "allele": allele,
            "gene_family": gene_family,
            "element_type": element_type,
            "drug_class": drug_class,
            "limit": limit,
            "start": start,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "NCBI_AMR_reference_gene_lookup",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["NCBI_AMR_reference_gene_lookup"]
