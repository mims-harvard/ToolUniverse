"""
RatGTEx_get_significant_cis_eqtls

Get significant single-tissue cis-eQTL variant–gene pairs for a rat gene in RatGTEx v4. Use tissu...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def RatGTEx_get_significant_cis_eqtls(
    gene_id: str,
    tissue_ids: Optional[list[str]] = None,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get significant single-tissue cis-eQTL variant–gene pairs for a rat gene in RatGTEx v4. Use tissu...

    Parameters
    ----------
    gene_id : str
        Rat gene symbol or RatGTEx annotation ID, such as Cd300lf.
    tissue_ids : list[str]
        RatGTEx tissue IDs, such as Liver or Brain. Omit to include all tissues.
    limit : int
        Maximum number of rows per page.
    offset : int
        Number of rows to skip. Advance by the number of rows returned while more rem...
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
            "gene_id": gene_id,
            "tissue_ids": tissue_ids,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "RatGTEx_get_significant_cis_eqtls",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["RatGTEx_get_significant_cis_eqtls"]
