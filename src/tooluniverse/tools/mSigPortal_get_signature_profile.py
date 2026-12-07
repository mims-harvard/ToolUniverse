"""
mSigPortal_get_signature_profile

Get the per-mutation-type contribution vector (profile) of a reference mutational signature from ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def mSigPortal_get_signature_profile(
    signatureSetName: str,
    operation: Optional[str] = "get_signature_profile",
    signatureName: Optional[str] = None,
    source: Optional[str] = "Reference_signatures",
    profile: Optional[str] = None,
    matrix: Optional[int] = None,
    strategy: Optional[str] = None,
    study: Optional[str] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the per-mutation-type contribution vector (profile) of a reference mutational signature from ...

    Parameters
    ----------
    operation : str
        Operation (fixed).
    signatureSetName : str
        Exact signature-set name, e.g. 'COSMIC_v3.4_Signatures_GRCh37_SBS96'. Require...
    signatureName : str
        Signature to return, e.g. 'SBS4'. If omitted, all signatures in the set are r...
    source : str
        Signature source (default 'Reference_signatures').
    profile : str
        Mutation profile type: SBS, DBS, ID, CN, SV. Optional; disambiguates when a s...
    matrix : int
        Matrix size, e.g. 96, 78, 83. Optional filter.
    strategy : str
        Sequencing strategy, e.g. 'WGS'. Optional filter.
    study : str
        Study identifier. Optional filter.
    limit : int
        Max rows to return. Omit to return the full profile (e.g. all 96 SBS96 channe...
    offset : int
        Zero-based pagination offset.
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
            "signatureSetName": signatureSetName,
            "signatureName": signatureName,
            "source": source,
            "profile": profile,
            "matrix": matrix,
            "strategy": strategy,
            "study": study,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "mSigPortal_get_signature_profile",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["mSigPortal_get_signature_profile"]
