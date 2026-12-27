"""
ORD_find_reactions_by_compound

Find organic-synthesis reactions in the Open Reaction Database (open-reaction-database.org) that ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ORD_find_reactions_by_compound(
    operation: Optional[str] = None,
    name: Optional[str] = None,
    smiles: Optional[str] = None,
    role: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Find organic-synthesis reactions in the Open Reaction Database (open-reaction-database.org) that ...

    Parameters
    ----------
    operation : str
        Operation selector (fixed to 'find_reactions_by_compound' for this tool; norm...
    name : str
        Compound name, resolved to a structure by ORD (e.g. 'palladium acetate', 'tri...
    smiles : str
        Exact compound SMILES (e.g. 'CC(=O)Oc1ccccc1C(=O)O' for aspirin). Alternative...
    role : str
        Restrict to a reaction role: 'REACTANT', 'REAGENT', 'SOLVENT', 'CATALYST', 'I...
    limit : int
        Maximum number of reaction IDs to return (1-1000). Null returns the server de...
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
            "name": name,
            "smiles": smiles,
            "role": role,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ORD_find_reactions_by_compound",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ORD_find_reactions_by_compound"]
