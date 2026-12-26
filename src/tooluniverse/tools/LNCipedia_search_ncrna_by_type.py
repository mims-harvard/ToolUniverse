"""
LNCipedia_search_ncrna_by_type

Search any RNAcentral non-coding RNA type with exact offset pagination. Supports miRNA, lncRNA, r...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def LNCipedia_search_ncrna_by_type(
    query: str,
    rna_type: Optional[str] = None,
    species: Optional[str] = None,
    size: Optional[int] = 10,
    start: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search any RNAcentral non-coding RNA type with exact offset pagination. Supports miRNA, lncRNA, r...

    Parameters
    ----------
    query : str
        Search query: gene name, keyword, or accession. Use '*' for all entries of th...
    rna_type : str
        RNA type filter: miRNA, lncRNA, rRNA, tRNA, snRNA, snoRNA, piRNA, pre_miRNA, ...
    species : str
        Species to filter by: a scientific name ('Homo sapiens'), a common name ('cow...
    size : int
        Number of results per page (1-100).
    start : int
        Zero-based EBI Search result offset. Continue with next_start.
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
            "query": query,
            "rna_type": rna_type,
            "species": species,
            "size": size,
            "start": start,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "LNCipedia_search_ncrna_by_type",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["LNCipedia_search_ncrna_by_type"]
