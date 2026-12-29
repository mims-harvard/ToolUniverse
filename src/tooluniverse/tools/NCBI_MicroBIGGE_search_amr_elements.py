"""
NCBI_MicroBIGGE_search_amr_elements

Search NCBI Pathogen Detection MicroBIGG-E for AMR, stress-response and virulence gene elements t...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def NCBI_MicroBIGGE_search_amr_elements(
    operation: Optional[str] = None,
    query: Optional[str] = None,
    element_symbol: Optional[str] = None,
    organism: Optional[str] = None,
    element_type: Optional[str] = None,
    drug_class: Optional[str] = None,
    limit: Optional[int] = None,
    start: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search NCBI Pathogen Detection MicroBIGG-E for AMR, stress-response and virulence gene elements t...

    Parameters
    ----------
    operation : str
        Operation selector (fixed).
    query : str
        Free-text search over element symbol/name and other fields (e.g. 'blaKPC', 'c...
    element_symbol : str
        Gene/allele symbol to match, case-insensitive, e.g. 'blaNDM-1', 'mcr-1.1' (al...
    organism : str
        NCBI Pathogen Detection taxgroup name, case-insensitive, e.g. 'Klebsiella pne...
    element_type : str
        Element type: AMR, STRESS or VIRULENCE (case-insensitive).
    drug_class : str
        AMRFinderPlus drug class, e.g. 'BETA-LACTAM', 'QUINOLONE', 'AMINOGLYCOSIDE' (...
    limit : int
        Max records to return, 1-200 (default 20).
    start : int
        Zero-based offset into the result set for pagination (default 0).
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
            "query": query,
            "element_symbol": element_symbol,
            "organism": organism,
            "element_type": element_type,
            "drug_class": drug_class,
            "limit": limit,
            "start": start,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "NCBI_MicroBIGGE_search_amr_elements",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["NCBI_MicroBIGGE_search_amr_elements"]
