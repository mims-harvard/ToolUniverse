"""
LncBook_resolve_transcript_id

Resolve a lncRNA transcript identifier to its LncBook gene in LncBook 2.0 (NGDC/CNCB). Accepts Ln...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def LncBook_resolve_transcript_id(
    transcript_id: str,
    operation: Optional[str] = "resolve_transcript_id",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Resolve a lncRNA transcript identifier to its LncBook gene in LncBook 2.0 (NGDC/CNCB). Accepts Ln...

    Parameters
    ----------
    operation : str
        Operation (fixed)
    transcript_id : str
        Required: transcript identifier, e.g. 'HOTAIR:11' or 'HSALNT0189446'.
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
        for k, v in {"operation": operation, "transcript_id": transcript_id}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "LncBook_resolve_transcript_id",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["LncBook_resolve_transcript_id"]
