"""
GtoPdb_search_ligands

Find a ligand in the Guide to Pharmacology (GtoPdb) by name, type or approval: drugs, natural pro...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def GtoPdb_search_ligands(
    name: Optional[str] = None,
    type_: Optional[str] = None,
    approved: Optional[bool] = None,
    query: Optional[str] = None,
    limit: Optional[int] = 25,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Find a ligand in the Guide to Pharmacology (GtoPdb) by name, type or approval: drugs, natural pro...

    Parameters
    ----------
    name : str
        Ligand name, INN or synonym, e.g. 'aspirin', 'morphine', 'semaglutide'. Every...
    type_ : str
        Ligand type: 'Synthetic organic', 'Peptide', 'Natural product', 'Metabolite',...
    approved : bool
        true keeps only approved drugs (2,266 of them). false or omitted means all li...
    query : str
        Alias for 'name'.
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
            "name": name,
            "type": type_,
            "approved": approved,
            "query": query,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "GtoPdb_search_ligands",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["GtoPdb_search_ligands"]
