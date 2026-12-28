"""
Enrichr_enrich

Perform gene set enrichment analysis using Enrichr. Submit a list of genes and get enriched terms...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Enrichr_enrich(
    gene_list: list[str],
    operation: Optional[str] = "enrich",
    library: Optional[str] = "GO_Biological_Process_2023",
    top_n: Optional[int] = 10,
    species: Optional[str | int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Perform gene set enrichment analysis using Enrichr. Submit a list of genes and get enriched terms...

    Parameters
    ----------
    operation : str
        Operation type (fixed: enrich)
    gene_list : list[str]
        List of gene symbols (e.g., ['TP53', 'BRCA1', 'EGFR']). Minimum 1 gene.
    library : str
        Enrichr library name (default: GO_Biological_Process_2023). Common: GO_Biolog...
    top_n : int
        Number of top enriched terms to return (default: 10)
    species : str | int
        Organism instance to query: 'human' (default), 'mouse', 'fly' (FlyEnrichr), '...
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
            "gene_list": gene_list,
            "library": library,
            "top_n": top_n,
            "species": species,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Enrichr_enrich",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Enrichr_enrich"]
