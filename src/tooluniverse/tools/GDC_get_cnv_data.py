"""
GDC_get_cnv_data

Copy number data from GDC/TCGA. With gene_symbol: how many cases of the project have the gene amp...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def GDC_get_cnv_data(
    project_id: str,
    gene_symbol: Optional[str] = None,
    size: Optional[int] = 10,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Copy number data from GDC/TCGA. With gene_symbol: how many cases of the project have the gene amp...

    Parameters
    ----------
    project_id : str
        GDC project (e.g., 'TCGA-BRCA')
    gene_symbol : str
        HGNC gene symbol (e.g. 'ERBB2'). Adds the gene's copy number changes across t...
    size : int
        Number of files to list (1-100).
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
            "gene_symbol": gene_symbol,
            "size": size,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "GDC_get_cnv_data",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["GDC_get_cnv_data"]
