"""
BioGRIDORCS_list_screens

List curated CRISPR loss-of-function screens in BioGRID-ORCS (the Open Repository of CRISPR Scree...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def BioGRIDORCS_list_screens(
    organism: Optional[int | str] = None,
    source: Optional[str] = None,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List curated CRISPR loss-of-function screens in BioGRID-ORCS (the Open Repository of CRISPR Scree...

    Parameters
    ----------
    organism : int | str
        Organism name (e.g. 'Homo sapiens', 'Mus musculus') or NCBI taxonomy ID (e.g....
    source : str
        Filter by screen source/dataset label (e.g. 'PUBMED', a curator source). Leav...
    limit : int
        Maximum screens to return on this page (default 100, max 10000).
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
            "organism": organism,
            "source": source,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "BioGRIDORCS_list_screens",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["BioGRIDORCS_list_screens"]
