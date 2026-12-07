"""
BioGRIDORCS_get_screen

Retrieve the per-gene results of a single BioGRID-ORCS CRISPR screen by its numeric screen id. Re...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def BioGRIDORCS_get_screen(
    screen_id: int | str,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve the per-gene results of a single BioGRID-ORCS CRISPR screen by its numeric screen id. Re...

    Parameters
    ----------
    screen_id : int | str
        Numeric BioGRID-ORCS screen id (e.g. 1). Obtain from BioGRIDORCS_list_screens.
    limit : int
        Maximum gene records to return on this page (default 100, max 10000).
    offset : int
        Zero-based record offset for pagination. Continue with metadata.next_offset w...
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
        for k, v in {"screen_id": screen_id, "limit": limit, "offset": offset}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "BioGRIDORCS_get_screen",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["BioGRIDORCS_get_screen"]
