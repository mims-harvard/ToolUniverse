"""
PubChem_get_compound_bioactivity

Get the bioassays a compound was tested in, by CID: a table with one row per result giving the as...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PubChem_get_compound_bioactivity(
    cid: int,
    limit: Optional[int] = 200,
    offset: Optional[int] = 0,
    activity_outcome: Optional[str] = None,
    target_gene_id: Optional[int | str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the bioassays a compound was tested in, by CID: a table with one row per result giving the as...

    Parameters
    ----------
    cid : int
        PubChem Compound ID
    limit : int
        Maximum number of rows to return (default 200). metadata.total_results gives ...
    offset : int
        Zero-based position to start from; pass metadata.next_offset to get the next ...
    activity_outcome : str
        Keep only the assays with this outcome (optional). metadata.outcome_counts gi...
    target_gene_id : int | str
        Keep only the assays against this NCBI Gene ID (optional), e.g. 5743 for PTGS2.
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
            "cid": cid,
            "limit": limit,
            "offset": offset,
            "activity_outcome": activity_outcome,
            "target_gene_id": target_gene_id,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PubChem_get_compound_bioactivity",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PubChem_get_compound_bioactivity"]
