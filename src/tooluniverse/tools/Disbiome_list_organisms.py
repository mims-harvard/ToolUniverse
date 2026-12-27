"""
Disbiome_list_organisms

List the organisms (microbial taxa) curated in Disbiome (name, scientific name, NCBI taxon id, SI...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Disbiome_list_organisms(
    operation: Optional[str] = None,
    search: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List the organisms (microbial taxa) curated in Disbiome (name, scientific name, NCBI taxon id, SI...

    Parameters
    ----------
    operation : str
        Operation (fixed).
    search : str
        Optional substring filter on organism name.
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
        for k, v in {"operation": operation, "search": search}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Disbiome_list_organisms",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Disbiome_list_organisms"]
