"""
KEGG_get_brite_hierarchy

Get the full hierarchical classification tree for a specific KEGG BRITE hierarchy in JSON format....
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def KEGG_get_brite_hierarchy(
    hierarchy_id: str,
    branch: Optional[str] = None,
    max_depth: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the full hierarchical classification tree for a specific KEGG BRITE hierarchy in JSON format....

    Parameters
    ----------
    hierarchy_id : str
        KEGG BRITE hierarchy ID. Examples: 'ko01000' (Enzymes), 'ko01001' (Protein ki...
    branch : str
        Return only the nodes whose name starts with this text, e.g. '2.7.11' in ko01...
    max_depth : int
        Return only this many levels; a node that was cut carries 'hidden_children', ...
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
            "hierarchy_id": hierarchy_id,
            "branch": branch,
            "max_depth": max_depth,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "KEGG_get_brite_hierarchy",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["KEGG_get_brite_hierarchy"]
