"""
ScanProsite_find_proteins_with_motif

Reverse PROSITE lookup via InterPro: given a PROSITE signature accession, return the UniProt prot...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ScanProsite_find_proteins_with_motif(
    signature_ac: str,
    db: Optional[str] = "sprot",
    max_results: Optional[int] = 50,
    cursor: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Reverse PROSITE lookup via InterPro: given a PROSITE signature accession, return the UniProt prot...

    Parameters
    ----------
    signature_ac : str
        PROSITE signature accession starting with 'PS'. Examples: 'PS00022' (EGF_1), ...
    db : str
        UniProt subset to search: 'sprot' = reviewed Swiss-Prot (default), 'trembl' =...
    max_results : int
        Maximum proteins to return on this page (default 50, max 200).
    cursor : str
        Opaque forward-pagination token from a previous call's metadata.next_cursor; ...
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    list[Any] | dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {
            "signature_ac": signature_ac,
            "db": db,
            "max_results": max_results,
            "cursor": cursor,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ScanProsite_find_proteins_with_motif",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ScanProsite_find_proteins_with_motif"]
