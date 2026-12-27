"""
Refget_get_sequence

Retrieve a reference DNA sequence by checksum from the GA4GH refget service at the European Nucle...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Refget_get_sequence(
    checksum: str,
    operation: Optional[str] = "get_sequence",
    start: Optional[int] = None,
    end: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve a reference DNA sequence by checksum from the GA4GH refget service at the European Nucle...

    Parameters
    ----------
    operation : str
        Operation type
    checksum : str
        Sequence MD5 checksum, e.g. 'c68f52674c9fb33aef52dcf399755519' (human GRCh38 ...
    start : int
        0-based inclusive start of the subsequence window. Use with end to bound the ...
    end : int
        0-based exclusive end of the subsequence window. Must be greater than start.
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
        for k, v in {
            "operation": operation,
            "checksum": checksum,
            "start": start,
            "end": end,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Refget_get_sequence",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Refget_get_sequence"]
