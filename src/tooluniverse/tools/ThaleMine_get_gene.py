"""
ThaleMine_get_gene

Get the TAIR/Araport-curated Arabidopsis gene record from ThaleMine (the InterMine at the BAR). R...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ThaleMine_get_gene(
    gene: str,
    organism: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the TAIR/Araport-curated Arabidopsis gene record from ThaleMine (the InterMine at the BAR). R...

    Parameters
    ----------
    gene : str
        Arabidopsis locus id, gene symbol or synonym, e.g. 'AT4G18960', 'AG' or 'AGAM...
    organism : str
        Organism short name scoping the LOOKUP, e.g. 'A. thaliana' (default).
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
        k: v for k, v in {"gene": gene, "organism": organism}.items() if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ThaleMine_get_gene",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ThaleMine_get_gene"]
