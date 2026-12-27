"""
COCONUT_get_compound

Get a single COCONUT natural-product compound by its COCONUT identifier (e.g. 'CNP0103504'). Retu...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def COCONUT_get_compound(
    coconut_id: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get a single COCONUT natural-product compound by its COCONUT identifier (e.g. 'CNP0103504'). Retu...

    Parameters
    ----------
    coconut_id : str
        COCONUT compound id: 'CNP' + 7 digits, optional '.<version>' (e.g. 'CNP010350...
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
    _args = {k: v for k, v in {"coconut_id": coconut_id}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "COCONUT_get_compound",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["COCONUT_get_compound"]
