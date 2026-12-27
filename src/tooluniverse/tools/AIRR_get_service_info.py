"""
AIRR_get_service_info

Get the service information for a public AIRR Data Commons repository: repository title, ADC API ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def AIRR_get_service_info(
    repository: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the service information for a public AIRR Data Commons repository: repository title, ADC API ...

    Parameters
    ----------
    repository : str
        ADC repository: 'ireceptor' (iReceptor Public Archive, default) or 'vdjserver...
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
    _args = {k: v for k, v in {"repository": repository}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "AIRR_get_service_info",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["AIRR_get_service_info"]
