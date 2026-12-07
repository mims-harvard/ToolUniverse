"""
MoNA_count_spectra

Count how many MoNA (MassBank of North America) spectra match a query, without retrieving the rec...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def MoNA_count_spectra(
    compound_name: Optional[str] = None,
    inchikey: Optional[str] = None,
    molecular_formula: Optional[str] = None,
    query: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Count how many MoNA (MassBank of North America) spectra match a query, without retrieving the rec...

    Parameters
    ----------
    compound_name : str
        Compound/metabolite name, e.g. 'Caffeine'.
    inchikey : str
        Full InChIKey (alternative to compound_name).
    molecular_formula : str
        Molecular formula, e.g. 'C8H10N4O2' (alternative to compound_name).
    query : str
        Raw MoNA spring-filter query (overrides the convenience filters when given).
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
            "compound_name": compound_name,
            "inchikey": inchikey,
            "molecular_formula": molecular_formula,
            "query": query,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "MoNA_count_spectra",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["MoNA_count_spectra"]
