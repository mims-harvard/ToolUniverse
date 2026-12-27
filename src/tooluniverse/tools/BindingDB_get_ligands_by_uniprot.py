"""
BindingDB_get_ligands_by_uniprot

Get binding affinity data (Ki, IC50, Kd) for a single protein by UniProt ID. Returns SMILES struc...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def BindingDB_get_ligands_by_uniprot(
    uniprot_id: str,
    affinity_cutoff: Optional[int] = 10000,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get binding affinity data (Ki, IC50, Kd) for a single protein by UniProt ID. Returns SMILES struc...

    Parameters
    ----------
    affinity_cutoff : int
        Maximum affinity in nM (default: 10000)
    uniprot_id : str
        UniProt accession ID (e.g., P00533 for EGFR)
    limit : int
        How many measurements to return, strongest first (default 100). total_affinit...
    offset : int
        How many to skip (default 0). Continue with next_offset while has_more is true.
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
            "affinity_cutoff": affinity_cutoff,
            "uniprot_id": uniprot_id,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "BindingDB_get_ligands_by_uniprot",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["BindingDB_get_ligands_by_uniprot"]
