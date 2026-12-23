"""
ESMAtlas_get_structure

UNAVAILABLE (checked 2026-12-23): api.esmatlas.com answers every request with HTTP 410 Gone. The ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ESMAtlas_get_structure(
    mgnify_id: str,
    format: Optional[str] = "pdb",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    UNAVAILABLE (checked 2026-12-23): api.esmatlas.com answers every request with HTTP 410 Gone. The ...

    Parameters
    ----------
    mgnify_id : str
        MGnify protein identifier, e.g. 'MGYP000911143359'.
    format : str
        Structure format: 'pdb' (default) or 'mmcif'.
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
        for k, v in {"mgnify_id": mgnify_id, "format": format}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ESMAtlas_get_structure",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ESMAtlas_get_structure"]
