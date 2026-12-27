"""
PathwayCommons_get_neighborhood

Get an interaction neighborhood from Pathway Commons. The API's extended TXT response contains bo...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PathwayCommons_get_neighborhood(
    gene: str,
    limit: Optional[int] = 1,
    datasource: Optional[str] = None,
    organism: Optional[str | int] = None,
    direction: Optional[str] = None,
    pattern: Optional[list[str]] = None,
    subpw: Optional[bool] = None,
    max_results: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get an interaction neighborhood from Pathway Commons. The API's extended TXT response contains bo...

    Parameters
    ----------
    gene : str
        Pathway Commons source identifier. A full BioPAX URI from PathwayCommons_sear...
    limit : int
        Graph search depth (1 = direct neighbors, 2 = neighbors of neighbors). Defaul...
    datasource : str
        Filter by data source: reactome, kegg, biogrid, intact, hprd, pid, corum, ctd...
    organism : str | int
        Optional organism filter, preferably an NCBI taxonomy ID such as 9606. Common...
    direction : str
        Graph traversal direction; default is undirected.
    pattern : list[str]
        Optional SIF interaction-type filters.
    subpw : bool
        Whether graph traversal may enter sub-pathways. Omit to use the upstream defa...
    max_results : int
        Maximum number of interactions to return (default: 100)
    offset : int
        Zero-based interaction offset. Continue with metadata.next_offset.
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
            "limit": limit,
            "datasource": datasource,
            "organism": organism,
            "direction": direction,
            "pattern": pattern,
            "subpw": subpw,
            "max_results": max_results,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PathwayCommons_get_neighborhood",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PathwayCommons_get_neighborhood"]
