"""
MSigDB_get_hallmark_geneset

Retrieve a Hallmark gene set from MSigDB. The Hallmark collection (H) contains 50 gene sets repre...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def MSigDB_get_hallmark_geneset(
    pathway_name: str,
    species: Optional[str | int] = "auto",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve a Hallmark gene set from MSigDB. The Hallmark collection (H) contains 50 gene sets repre...

    Parameters
    ----------
    pathway_name : str
        Hallmark pathway name without the 'HALLMARK_' prefix (will be auto-prepended)...
    species : str | int
        MSigDB collection to query. 'auto' (default) tries human then mouse. Use 'mou...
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
        for k, v in {"pathway_name": pathway_name, "species": species}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "MSigDB_get_hallmark_geneset",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["MSigDB_get_hallmark_geneset"]
