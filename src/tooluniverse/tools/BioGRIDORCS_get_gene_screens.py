"""
BioGRIDORCS_get_gene_screens

Find every BioGRID-ORCS CRISPR screen in which a gene (given by NCBI Entrez Gene ID) was scored, ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def BioGRIDORCS_get_gene_screens(
    gene_id: int | str,
    hits_only: Optional[bool] = True,
    organism: Optional[int | str] = None,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Find every BioGRID-ORCS CRISPR screen in which a gene (given by NCBI Entrez Gene ID) was scored, ...

    Parameters
    ----------
    gene_id : int | str
        NCBI Entrez Gene ID (e.g. 7157 for TP53, 1017 for CDK2). Not a gene symbol.
    hits_only : bool
        If true (default), return only screens where the gene was called a hit. If fa...
    organism : int | str
        Optional organism filter: name (e.g. 'Homo sapiens') or NCBI taxonomy ID (e.g...
    limit : int
        Maximum records to return on this page (default 100, max 10000).
    offset : int
        Zero-based record offset for pagination. Continue with metadata.next_offset w...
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
            "gene_id": gene_id,
            "hits_only": hits_only,
            "organism": organism,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "BioGRIDORCS_get_gene_screens",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["BioGRIDORCS_get_gene_screens"]
