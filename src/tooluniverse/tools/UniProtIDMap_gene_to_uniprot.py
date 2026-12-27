"""
UniProtIDMap_gene_to_uniprot

Convert gene symbols to UniProt accessions for a taxonomy. All upstream pages are fetched and exp...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def UniProtIDMap_gene_to_uniprot(
    gene_names: str,
    tax_id: Optional[int | str] = 9606,
    reviewed_only: Optional[bool] = None,
    limit: Optional[int] = 500,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Convert gene symbols to UniProt accessions for a taxonomy. All upstream pages are fetched and exp...

    Parameters
    ----------
    gene_names : str
        Comma-separated gene symbols. Examples: 'TP53', 'BRCA1,TP53,EGFR,KRAS', 'INS,...
    tax_id : int | str
        NCBI Taxonomy ID restricting the species searched. Optional; when omitted it ...
    reviewed_only : bool
        If true, return only Swiss-Prot (reviewed) entries. Default: false (all UniPr...
    limit : int
        Maximum mappings to return in this local page.
    offset : int
        Zero-based mapping offset; continue with next_offset.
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
            "gene_names": gene_names,
            "tax_id": tax_id,
            "reviewed_only": reviewed_only,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "UniProtIDMap_gene_to_uniprot",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["UniProtIDMap_gene_to_uniprot"]
