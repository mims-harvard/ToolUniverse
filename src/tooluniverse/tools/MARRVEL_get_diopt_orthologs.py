"""
MARRVEL_get_diopt_orthologs

List a human gene's orthologs across model organisms via MARRVEL's DIOPT (DRSC Integrative Orthol...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def MARRVEL_get_diopt_orthologs(
    symbol: Optional[str] = None,
    gene_symbol: Optional[str] = None,
    gene: Optional[str] = None,
    entrez_id: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List a human gene's orthologs across model organisms via MARRVEL's DIOPT (DRSC Integrative Orthol...

    Parameters
    ----------
    symbol : str
        HGNC gene symbol, e.g. 'PINK1', 'CFTR'. Alternative to entrez_id.
    gene_symbol : str
        Alias for symbol. Multiple supplied aliases must agree.
    gene : str
        Alias for symbol. Multiple supplied aliases must agree.
    entrez_id : int
        Human NCBI Entrez gene ID, e.g. 1080 for CFTR. Alternative to symbol; skips s...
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
            "symbol": symbol,
            "gene_symbol": gene_symbol,
            "gene": gene,
            "entrez_id": entrez_id,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "MARRVEL_get_diopt_orthologs",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["MARRVEL_get_diopt_orthologs"]
