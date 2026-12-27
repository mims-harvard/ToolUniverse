"""
PED_search_entries

Browse the Protein Ensemble Database (PED) of deposited conformational ensembles for intrinsicall...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PED_search_entries(
    uniprot_acc: Optional[str] = None,
    limit: Optional[int] = 20,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Browse the Protein Ensemble Database (PED) of deposited conformational ensembles for intrinsicall...

    Parameters
    ----------
    uniprot_acc : str
        UniProt accession to filter ensembles by (e.g. 'P04637'). Omit to browse all ...
    limit : int
        Max rows to return (1-100, default 20).
    offset : int
        0-based pagination offset (default 0).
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
            "uniprot_acc": uniprot_acc,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PED_search_entries",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PED_search_entries"]
