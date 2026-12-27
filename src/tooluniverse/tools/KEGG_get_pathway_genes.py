"""
KEGG_get_pathway_genes

Get all genes in a KEGG pathway. Returns KEGG gene IDs and gene symbols, in the same order, for a...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def KEGG_get_pathway_genes(
    pathway_id: str,
    organism: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get all genes in a KEGG pathway. Returns KEGG gene IDs and gene symbols, in the same order, for a...

    Parameters
    ----------
    pathway_id : str
        KEGG pathway identifier (e.g., 'hsa04115' for p53 signaling pathway, 'hsa0411...
    organism : str
        KEGG organism code, used only when pathway_id is a reference ID ('map04910')....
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
        for k, v in {"pathway_id": pathway_id, "organism": organism}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "KEGG_get_pathway_genes",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["KEGG_get_pathway_genes"]
