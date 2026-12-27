"""
HAGR_CellAge_get_gene

Get cellular-senescence annotations for a human gene from CellAge (HAGR, genomics.senescence.info...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def HAGR_CellAge_get_gene(
    symbol: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get cellular-senescence annotations for a human gene from CellAge (HAGR, genomics.senescence.info...

    Parameters
    ----------
    symbol : str
        Human gene symbol (case-insensitive), e.g. 'TP53', 'CDKN2A', 'CDKN1A'.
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
    _args = {k: v for k, v in {"symbol": symbol}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "HAGR_CellAge_get_gene",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["HAGR_CellAge_get_gene"]
