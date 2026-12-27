"""
CORUM_get_complex

Get the complete CORUM record for a mammalian protein complex by its numeric complex_id (obtain o...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CORUM_get_complex(
    complex_id: int,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the complete CORUM record for a mammalian protein complex by its numeric complex_id (obtain o...

    Parameters
    ----------
    complex_id : int
        CORUM numeric complex identifier (e.g. 964 for the BRCA1-RAD50-MRE11-NBS1 com...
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
            "name": "CORUM_get_complex",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CORUM_get_complex"]
