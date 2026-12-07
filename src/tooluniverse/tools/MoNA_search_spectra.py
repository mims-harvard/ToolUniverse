"""
MoNA_search_spectra

Search MoNA (MassBank of North America, ~3.6M MS/MS spectra aggregating MassBank, GNPS, ReSpect a...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def MoNA_search_spectra(
    compound_name: Optional[str] = None,
    inchikey: Optional[str] = None,
    molecular_formula: Optional[str] = None,
    query: Optional[str] = None,
    size: Optional[int] = None,
    page: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search MoNA (MassBank of North America, ~3.6M MS/MS spectra aggregating MassBank, GNPS, ReSpect a...

    Parameters
    ----------
    compound_name : str
        Compound/metabolite name, e.g. 'Caffeine'. Matched against MoNA compound names.
    inchikey : str
        Full InChIKey, e.g. 'RYYVLZVUVIJVGH-UHFFFAOYSA-N' (alternative to compound_na...
    molecular_formula : str
        Molecular formula, e.g. 'C8H10N4O2' (alternative to compound_name).
    query : str
        Raw MoNA spring-filter query, e.g. "compound.names.name:'Caffeine' and exists...
    size : int
        Max spectra to return (1-50, default 10).
    page : int
        Zero-based result page (default 0).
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
            "size": size,
            "page": page,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "MoNA_search_spectra",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["MoNA_search_spectra"]
