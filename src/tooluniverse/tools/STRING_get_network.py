"""
STRING_get_network

Get the protein-protein interaction network for one or more proteins from STRING database. Return...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def STRING_get_network(
    identifiers: str,
    species: Optional[int | str] = 9606,
    limit: Optional[int] = 10,
    required_score: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Get the protein-protein interaction network for one or more proteins from STRING database. Return...

    Parameters
    ----------
    identifiers : str
        Protein identifier(s). For multiple proteins, separate with '\\r' (carriage re...
    species : int | str
        NCBI taxonomy ID. Examples: 9606 (human), 10090 (mouse), 7227 (Drosophila), 6...
    limit : int
        Maximum number of interaction partners to include (per protein). 0 = only int...
    required_score : int
        Minimum combined STRING score (0-1000). 400=medium, 700=high, 900=highest con...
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
            "identifiers": identifiers,
            "species": species,
            "limit": limit,
            "required_score": required_score,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "STRING_get_network",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["STRING_get_network"]
