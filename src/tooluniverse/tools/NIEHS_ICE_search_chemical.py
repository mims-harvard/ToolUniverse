"""
NIEHS_ICE_search_chemical

Search NIEHS ICE (Integrated Chemical Environment, NTP/NICEATM) for curated per-assay toxicology ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def NIEHS_ICE_search_chemical(
    chemid: str,
    assay: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search NIEHS ICE (Integrated Chemical Environment, NTP/NICEATM) for curated per-assay toxicology ...

    Parameters
    ----------
    chemid : str
        Chemical identifier: CASRN (e.g. '58-18-4'), DTXSID, InChIKey, or SMILES.
    assay : str
        Optional case-insensitive substring filter applied to each record's assay/end...
    limit : int
        Optional cap on the number of returned endpoint records; omit for all matches.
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
        for k, v in {"chemid": chemid, "assay": assay, "limit": limit}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "NIEHS_ICE_search_chemical",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["NIEHS_ICE_search_chemical"]
