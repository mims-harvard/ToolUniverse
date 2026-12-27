"""
BugSigDB_search_signatures

Search BugSigDB for published microbial signatures (microbes increased or decreased in a host con...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def BugSigDB_search_signatures(
    operation: Optional[str] = None,
    condition: Optional[str] = None,
    body_site: Optional[str] = None,
    taxon: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search BugSigDB for published microbial signatures (microbes increased or decreased in a host con...

    Parameters
    ----------
    operation : str
        Operation (fixed).
    condition : str
        Host condition/disease to match, e.g. 'Colorectal cancer'. Use BugSigDB_list_...
    body_site : str
        Body site to match, e.g. 'Feces', 'Oral cavity'.
    taxon : str
        Microbial taxon name to match within a signature's member taxa, e.g. 'Fusobac...
    limit : int
        Max signatures to return (default 50).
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
            "condition": condition,
            "body_site": body_site,
            "taxon": taxon,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "BugSigDB_search_signatures",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["BugSigDB_search_signatures"]
