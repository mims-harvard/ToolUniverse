"""
ModelArchive_list_models

List released models in the ModelArchive catalogue, newest first, with pagination. Returns total_...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ModelArchive_list_models(
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List released models in the ModelArchive catalogue, newest first, with pagination. Returns total_...

    Parameters
    ----------
    limit : int
        Max models per page (1-250). Default 25.
    offset : int
        Zero-based offset into the catalogue. Default 0. Continue with next_offset wh...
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
        k: v for k, v in {"limit": limit, "offset": offset}.items() if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ModelArchive_list_models",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ModelArchive_list_models"]
