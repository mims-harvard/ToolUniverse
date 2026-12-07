"""
ESMAtlas_get_confidence

Get the per-residue confidence of an ESM Metagenomic Atlas prediction by MGnify protein ID (e.g. ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ESMAtlas_get_confidence(
    mgnify_id: str,
    include_pae: Optional[bool] = False,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the per-residue confidence of an ESM Metagenomic Atlas prediction by MGnify protein ID (e.g. ...

    Parameters
    ----------
    mgnify_id : str
        MGnify protein identifier, e.g. 'MGYP000911143359'.
    include_pae : bool
        Include the full predicted aligned error (PAE) matrix (large). Default false.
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
        for k, v in {"mgnify_id": mgnify_id, "include_pae": include_pae}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ESMAtlas_get_confidence",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ESMAtlas_get_confidence"]
