"""
mSigPortal_list_signature_sets

List mutational-signature sets and signatures available in mSigPortal (NCI/DCEG). Covers every CO...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def mSigPortal_list_signature_sets(
    operation: Optional[str] = "list_signature_sets",
    source: Optional[str] = None,
    profile: Optional[str] = None,
    matrix: Optional[int] = None,
    strategy: Optional[str] = None,
    study: Optional[str] = None,
    signatureSetName: Optional[str] = None,
    signatureName: Optional[str] = None,
    limit: Optional[int] = 500,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List mutational-signature sets and signatures available in mSigPortal (NCI/DCEG). Covers every CO...

    Parameters
    ----------
    operation : str
        Operation (fixed).
    source : str
        Signature source: 'Reference_signatures' (default, includes all COSMIC sets),...
    profile : str
        Mutation profile type: SBS, DBS, ID, CN, SV, RNA, or RS. Optional filter.
    matrix : int
        Matrix size, e.g. 96 (SBS96), 78 (DBS78), 83 (ID83), 48 (CN48). Optional filter.
    strategy : str
        Sequencing strategy, e.g. 'WGS' or 'WES'. Optional filter.
    study : str
        Study identifier, e.g. 'Reference' or 'PCAWG-PanCancer-NG2024-MuSiCal'. Optio...
    signatureSetName : str
        Exact signature-set name, e.g. 'COSMIC_v3.4_Signatures_GRCh37_SBS96'. Optiona...
    signatureName : str
        Signature name, e.g. 'SBS4'. Optional filter.
    limit : int
        Max records to return (default 500). Set higher to enumerate large sources.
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
            "source": source,
            "profile": profile,
            "matrix": matrix,
            "strategy": strategy,
            "study": study,
            "signatureSetName": signatureSetName,
            "signatureName": signatureName,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "mSigPortal_list_signature_sets",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["mSigPortal_list_signature_sets"]
