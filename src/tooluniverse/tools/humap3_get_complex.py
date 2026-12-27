"""
humap3_get_complex

Get the member composition of a single hu.MAP 3.0 predicted human protein complex by its hu.MAP i...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def humap3_get_complex(
    complex_id: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the member composition of a single hu.MAP 3.0 predicted human protein complex by its hu.MAP i...

    Parameters
    ----------
    complex_id : str
        hu.MAP 3.0 complex identifier (e.g. 'huMAP3_00011.1').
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
    _args = {k: v for k, v in {"complex_id": complex_id}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "humap3_get_complex",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["humap3_get_complex"]
