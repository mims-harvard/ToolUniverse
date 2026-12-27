"""
ZINC_search_by_smiles

Structure-search ZINC by SMILES on SmallWorld (https://sw.docking.org), the graph-search service ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ZINC_search_by_smiles(
    smiles: str,
    operation: Optional[str] = "search_by_smiles",
    dist: Optional[int] = 0,
    database: Optional[str] = "zinc20-all",
    count: Optional[int] = 10,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Structure-search ZINC by SMILES on SmallWorld (https://sw.docking.org), the graph-search service ...

    Parameters
    ----------
    operation : str
        Operation type
    smiles : str
        SMILES of the query structure. Examples: c1ccccc1 (benzene), CC(=O)Oc1ccccc1C...
    dist : int
        How many graph edits a hit may be from the query. 0 (default) returns the que...
    database : str
        Which ZINC set to search, resolved against SmallWorld's current release: zinc...
    count : int
        Maximum number of hits to return, nearest first (default: 10, max: 100).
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
            "operation": operation,
            "smiles": smiles,
            "dist": dist,
            "database": database,
            "count": count,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ZINC_search_by_smiles",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ZINC_search_by_smiles"]
