"""
GtoPdb_get_ligand_properties

Get the structure and computed molecular properties of one Guide to Pharmacology (GtoPdb) ligand ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def GtoPdb_get_ligand_properties(
    ligand_id: Optional[int] = None,
    ligandId: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the structure and computed molecular properties of one Guide to Pharmacology (GtoPdb) ligand ...

    Parameters
    ----------
    ligand_id : int
        GtoPdb ligand ID. Examples: 4139 (aspirin), 1135 (exenatide).
    ligandId : int
        Alias for ligand_id.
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
        for k, v in {"ligand_id": ligand_id, "ligandId": ligandId}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "GtoPdb_get_ligand_properties",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["GtoPdb_get_ligand_properties"]
