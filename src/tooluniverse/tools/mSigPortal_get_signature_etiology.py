"""
mSigPortal_get_signature_etiology

Get curated proposed etiologies/aetiologies for mutational signatures from mSigPortal. Each recor...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def mSigPortal_get_signature_etiology(
    operation: Optional[str] = "get_signature_etiology",
    signature: Optional[str] = None,
    etiology: Optional[str] = None,
    category: Optional[str] = None,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get curated proposed etiologies/aetiologies for mutational signatures from mSigPortal. Each recor...

    Parameters
    ----------
    operation : str
        Operation (fixed).
    signature : str
        Signature name to filter on, e.g. 'SBS4' or 'SBS7a'. Optional.
    etiology : str
        Proposed etiology to filter on, e.g. 'Smoking', 'UV light'. Optional.
    category : str
        Etiology category to filter on, e.g. 'CancerSpecificSignatures_2022'. Optional.
    limit : int
        Max records to return (default 100).
    offset : int
        Zero-based pagination offset (default 0).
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
            "signature": signature,
            "etiology": etiology,
            "category": category,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "mSigPortal_get_signature_etiology",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["mSigPortal_get_signature_etiology"]
