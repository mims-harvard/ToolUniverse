"""
NIAGADS_get_gene_associations

Get genetic associations with Alzheimer's disease and related traits for variants in a human gene...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def NIAGADS_get_gene_associations(
    gene: str,
    flank: Optional[int] = 0,
    limit: Optional[int] = 50,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get genetic associations with Alzheimer's disease and related traits for variants in a human gene...

    Parameters
    ----------
    gene : str
        Gene symbol or Ensembl gene ID, e.g. 'APOE' or 'ENSG00000130203'. Entrez IDs ...
    flank : int
        Base pairs to include on each side of the gene (0-1000000; default 0).
    limit : int
        Associations to return, most significant first (1-1000; default 50).
    offset : int
        Zero-based offset into the ranked associations. Continue with next_offset whi...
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
            "gene": gene,
            "flank": flank,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "NIAGADS_get_gene_associations",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["NIAGADS_get_gene_associations"]
