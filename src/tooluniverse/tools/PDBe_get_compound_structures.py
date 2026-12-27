"""
PDBe_get_compound_structures

Get every PDB structure containing a chemical compound through explicit limit/offset pages from P...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PDBe_get_compound_structures(
    comp_id: str,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    include_occurrences: Optional[bool] = False,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get every PDB structure containing a chemical compound through explicit limit/offset pages from P...

    Parameters
    ----------
    comp_id : str
        PDB chemical component ID (3-letter code). Examples: 'ATP', 'HEM', 'NAG', 'FA...
    limit : int
        Maximum structure-occurrence records to return
    offset : int
        Zero-based structure offset; continue with next_offset
    include_occurrences : bool
        Also return each entry's ligand_type and copy counts. This needs PDBe's unpag...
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
            "comp_id": comp_id,
            "limit": limit,
            "offset": offset,
            "include_occurrences": include_occurrences,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PDBe_get_compound_structures",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PDBe_get_compound_structures"]
