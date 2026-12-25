"""
PathwayCommons_paths_between

Find mechanistic paths connecting genes in Pathway Commons. Edge results are recoverably paginate...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PathwayCommons_paths_between(
    genes: list[str] | str,
    limit: Optional[int] = 1,
    datasource: Optional[str] = None,
    max_results: Optional[int] = 200,
    organism: Optional[str | int] = None,
    pattern: Optional[list[str]] = None,
    subpw: Optional[bool] = None,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Find mechanistic paths connecting genes in Pathway Commons. Edge results are recoverably paginate...

    Parameters
    ----------
    genes : list[str] | str
        Two or more source identifiers, e.g. ["BRCA1", "BRCA2", "TP53"], or a comma-s...
    limit : int
        Path length limit (graph search distance). Default 1 (direct mechanistic link...
    datasource : str
        Filter by data source: reactome, kegg, biogrid, intact, hprd, pid, corum, ctd...
    max_results : int
        Maximum number of edges to return (default: 200)
    organism : str | int
        Optional organism filter, preferably an NCBI taxonomy ID such as 9606. Common...
    pattern : list[str]
        Optional SIF interaction-type filters.
    subpw : bool
        Whether graph traversal may enter sub-pathways. Omit to use the upstream defa...
    offset : int
        Zero-based edge offset. Continue with metadata.next_offset.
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
            "genes": genes,
            "limit": limit,
            "datasource": datasource,
            "max_results": max_results,
            "organism": organism,
            "pattern": pattern,
            "subpw": subpw,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PathwayCommons_paths_between",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PathwayCommons_paths_between"]
