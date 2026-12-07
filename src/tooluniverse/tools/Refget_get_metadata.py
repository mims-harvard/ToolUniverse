"""
Refget_get_metadata

Retrieve metadata for a reference sequence by checksum from the GA4GH refget service at the Europ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Refget_get_metadata(
    checksum: str,
    operation: Optional[str] = "get_metadata",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve metadata for a reference sequence by checksum from the GA4GH refget service at the Europ...

    Parameters
    ----------
    operation : str
        Operation type
    checksum : str
        Sequence MD5 checksum, e.g. '6aef897c3d6ff0c78aff06ac189178dd' (human GRCh38 ...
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
        for k, v in {"operation": operation, "checksum": checksum}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Refget_get_metadata",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Refget_get_metadata"]
