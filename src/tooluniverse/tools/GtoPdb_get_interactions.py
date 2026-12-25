"""
GtoPdb_get_interactions

Get the curated ligand-target interactions of the Guide to Pharmacology (GtoPdb) for one target (...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def GtoPdb_get_interactions(
    gene_symbol: Optional[str] = None,
    targetId: Optional[int] = None,
    target_id: Optional[int] = None,
    ligandId: Optional[int] = None,
    ligand_id: Optional[int] = None,
    species: Optional[str] = None,
    limit: Optional[int] = 25,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the curated ligand-target interactions of the Guide to Pharmacology (GtoPdb) for one target (...

    Parameters
    ----------
    gene_symbol : str
        HGNC gene symbol of the target, e.g. 'KRAS', 'HTR1A', 'GLP1R'. Matched exactl...
    targetId : int
        GtoPdb target ID, from GtoPdb_search_targets. Examples: 1 (5-HT1A receptor), ...
    target_id : int
        Alias for targetId.
    ligandId : int
        GtoPdb ligand ID, from GtoPdb_search_ligands. Examples: 4139 (aspirin), 1135 ...
    ligand_id : int
        Alias for ligandId.
    species : str
        Keep only one species: 'Human', 'Mouse' or 'Rat', or part of another species'...
    limit : int
        Records on this page (1-200; default 25).
    offset : int
        Zero-based offset. Continue with next_offset while has_more is true.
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
            "gene_symbol": gene_symbol,
            "targetId": targetId,
            "target_id": target_id,
            "ligandId": ligandId,
            "ligand_id": ligand_id,
            "species": species,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "GtoPdb_get_interactions",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["GtoPdb_get_interactions"]
