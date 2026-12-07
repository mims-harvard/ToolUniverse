"""
LncBook_get_lncrna_genes

Retrieve human lncRNA gene annotation from LncBook 2.0 (NGDC/CNCB). Filter by HGNC-style symbol, ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def LncBook_get_lncrna_genes(
    operation: Optional[str] = "get_lncrna_genes",
    symbol: Optional[str] = None,
    geneid: Optional[str] = None,
    chromosome: Optional[str] = None,
    classification: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve human lncRNA gene annotation from LncBook 2.0 (NGDC/CNCB). Filter by HGNC-style symbol, ...

    Parameters
    ----------
    operation : str
        Operation (fixed)
    symbol : str
        lncRNA gene symbol, exact match (e.g. 'HOTAIR'). Alternative to geneid/chromo...
    geneid : str
        LncBook gene ID, exact match (e.g. 'HSALNG0091318').
    chromosome : str
        Chromosome, e.g. 'chr12' or 'chr21'.
    classification : str
        Gene class: 'intergenic', 'anti_sense', 'intronic', or 'sense_overlapping'.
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
            "symbol": symbol,
            "geneid": geneid,
            "chromosome": chromosome,
            "classification": classification,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "LncBook_get_lncrna_genes",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["LncBook_get_lncrna_genes"]
