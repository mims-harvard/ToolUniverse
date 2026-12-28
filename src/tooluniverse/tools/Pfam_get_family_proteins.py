"""
Pfam_get_family_proteins

Get proteins containing a specific Pfam domain, optionally filtered by species. Returns protein a...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Pfam_get_family_proteins(
    pfam_accession: str,
    max_results: Optional[int] = 20,
    cursor: Optional[str] = None,
    reviewed_only: Optional[bool] = True,
    tax_id: Optional[str | int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get proteins containing a specific Pfam domain, optionally filtered by species. Returns protein a...

    Parameters
    ----------
    pfam_accession : str
        Pfam family accession. Examples: 'PF00001' (7tm_1 GPCR), 'PF00076' (RRM_1), '...
    max_results : int
        Maximum number of proteins to return (default 20, max 100).
    cursor : str
        Opaque InterPro cursor returned as next_cursor by a previous call. Omit for t...
    reviewed_only : bool
        If true (default), return only SwissProt-reviewed proteins. Set false for all...
    tax_id : str | int
        NCBI taxonomy ID to filter by species. Examples: '9606' (human), '10090' (mou...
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
            "pfam_accession": pfam_accession,
            "max_results": max_results,
            "cursor": cursor,
            "reviewed_only": reviewed_only,
            "tax_id": tax_id,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Pfam_get_family_proteins",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Pfam_get_family_proteins"]
