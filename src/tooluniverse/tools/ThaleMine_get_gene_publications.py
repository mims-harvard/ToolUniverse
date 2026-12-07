"""
ThaleMine_get_gene_publications

Get the TAIR-curated literature attached to an Arabidopsis gene from ThaleMine (the InterMine at ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ThaleMine_get_gene_publications(
    gene: str,
    organism: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the TAIR-curated literature attached to an Arabidopsis gene from ThaleMine (the InterMine at ...

    Parameters
    ----------
    gene : str
        Arabidopsis locus id, gene symbol or synonym, e.g. 'AT4G18960', 'AG' or 'AGAM...
    organism : str
        Organism short name scoping the LOOKUP, e.g. 'A. thaliana' (default).
    limit : int
        Max publications to return, 1-200. Default 50.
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
        for k, v in {"gene": gene, "organism": organism, "limit": limit}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ThaleMine_get_gene_publications",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ThaleMine_get_gene_publications"]
