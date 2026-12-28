"""
NIAGADS_get_tracks

Get the study behind NIAGADS association tracks: description, publication, case and control count...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def NIAGADS_get_tracks(
    track_ids: list[str],
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the study behind NIAGADS association tracks: description, publication, case and control count...

    Parameters
    ----------
    track_ids : list[str]
        Track IDs (up to 50), e.g. ['NG00166_0472B88D_STD_OA'].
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
    _args = {k: v for k, v in {"track_ids": track_ids}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "NIAGADS_get_tracks",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["NIAGADS_get_tracks"]
