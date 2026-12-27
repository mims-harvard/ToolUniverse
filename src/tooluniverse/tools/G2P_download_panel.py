"""
G2P_download_panel

List the curated gene-disease records of a Gene2Phenotype (G2P) clinical panel, with filters and ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def G2P_download_panel(
    panel: str,
    confidence: Optional[str] = None,
    gene_symbol: Optional[str] = None,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    source: Optional[str] = "release",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    List the curated gene-disease records of a Gene2Phenotype (G2P) clinical panel, with filters and ...

    Parameters
    ----------
    panel : str
        Panel name (case-insensitive): 'DD' (developmental disorders), 'Cancer', 'Ske...
    confidence : str
        Keep only records with this confidence (optional).
    gene_symbol : str
        Keep only records of this gene (optional), e.g. 'SCN1A'.
    limit : int
        Maximum number of records to return (default 100; about 1 KB each).
    offset : int
        Zero-based position to start from; pass metadata.next_offset for the next page.
    source : str
        'release' (default) reads the monthly file. 'live' asks the G2P database for ...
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
            "panel": panel,
            "confidence": confidence,
            "gene_symbol": gene_symbol,
            "limit": limit,
            "offset": offset,
            "source": source,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "G2P_download_panel",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["G2P_download_panel"]
