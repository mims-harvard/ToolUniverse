"""
KLIFS_list_kinases

List kinases in the Kinase-Ligand Interaction Fingerprints and Structures (KLIFS) database. KLIFS...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def KLIFS_list_kinases(
    kinase_group: Optional[str] = None,
    species: Optional[str | int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    List kinases in the Kinase-Ligand Interaction Fingerprints and Structures (KLIFS) database. KLIFS...

    Parameters
    ----------
    kinase_group : str
        Filter by kinase group: 'TK' (tyrosine kinase), 'TKL' (TK-like), 'STE', 'CK1'...
    species : str | int
        Filter by species: 'Human', 'Mouse', 'Rat'. Common name ('human'), scientific...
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
        for k, v in {"kinase_group": kinase_group, "species": species}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "KLIFS_list_kinases",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["KLIFS_list_kinases"]
