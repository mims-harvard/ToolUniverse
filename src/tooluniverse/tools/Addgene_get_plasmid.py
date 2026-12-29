"""
Addgene_get_plasmid

Get detailed information about a specific Addgene plasmid by its catalog ID. Returns full record:...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Addgene_get_plasmid(
    plasmid_id: int,
    operation: Optional[str] = "get_plasmid",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get detailed information about a specific Addgene plasmid by its catalog ID. Returns full record:...

    Parameters
    ----------
    operation : str
        Operation type
    plasmid_id : int
        Addgene plasmid catalog ID (e.g., 39296 for pSpCas9(BB)-2A-Puro, 48138 for pX...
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
        for k, v in {"operation": operation, "plasmid_id": plasmid_id}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Addgene_get_plasmid",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Addgene_get_plasmid"]
