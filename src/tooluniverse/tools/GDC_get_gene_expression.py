"""
GDC_get_gene_expression

RNA-Seq expression from GDC/TCGA. With gene_id or gene_symbol: that gene's value in every case of...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def GDC_get_gene_expression(
    project_id: str,
    gene_id: Optional[str] = None,
    size: Optional[int] = 10,
    gene_symbol: Optional[str] = None,
    max_cases: Optional[int] = 100,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    RNA-Seq expression from GDC/TCGA. With gene_id or gene_symbol: that gene's value in every case of...

    Parameters
    ----------
    project_id : str
        GDC project (e.g., 'TCGA-BRCA', 'TCGA-LUAD', 'TCGA-GBM')
    gene_id : str
        Ensembl gene ID (e.g. 'ENSG00000141510' for TP53; a version suffix is ignored...
    size : int
        Number of files to list (1-100).
    gene_symbol : str
        HGNC gene symbol (e.g. 'TP53'), instead of gene_id.
    max_cases : int
        How many per-case values to list (the summary always covers all cases).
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
            "project_id": project_id,
            "gene_id": gene_id,
            "size": size,
            "gene_symbol": gene_symbol,
            "max_cases": max_cases,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "GDC_get_gene_expression",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["GDC_get_gene_expression"]
