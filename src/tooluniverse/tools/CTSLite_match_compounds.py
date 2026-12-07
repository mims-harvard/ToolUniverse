"""
CTSLite_match_compounds

Batch-resolve a list of compound identifiers against PubChem via CTS-Lite (Fiehn Lab Chemical Tra...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CTSLite_match_compounds(
    queries: list[str],
    query_type: Optional[str] = None,
    top_hit_only: Optional[bool] = None,
    first_block_matches: Optional[bool] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Batch-resolve a list of compound identifiers against PubChem via CTS-Lite (Fiehn Lab Chemical Tra...

    Parameters
    ----------
    queries : list[str]
        List of compound identifier strings to resolve, one entry per element (max 20...
    query_type : str
        Force every query to be read as one type instead of auto-detecting. One of: a...
    top_hit_only : bool
        If true (default), return only the single best-ranked hit per query. Set fals...
    first_block_matches : bool
        If true (default), an InChIKey with no exact match may match on its 14-charac...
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
            "queries": queries,
            "query_type": query_type,
            "top_hit_only": top_hit_only,
            "first_block_matches": first_block_matches,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CTSLite_match_compounds",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CTSLite_match_compounds"]
