"""
FactorBook_get_peak_motifs

Get the sequence motifs discovered de novo by MEME from a FactorBook/ENCODE TF ChIP-seq peak file...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def FactorBook_get_peak_motifs(
    operation: Optional[str] = "get_peak_motifs",
    peaks_accession: Optional[str] = None,
    factor: Optional[str] = None,
    cell_type: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the sequence motifs discovered de novo by MEME from a FactorBook/ENCODE TF ChIP-seq peak file...

    Parameters
    ----------
    operation : str
        Operation (fixed)
    peaks_accession : str
        ENCODE peak file accession, e.g. ENCFF660GHM (alternative to factor)
    factor : str
        TF/factor name, e.g. CTCF (alternative to peaks_accession)
    cell_type : str
        Restrict to a biosample/cell type (e.g. K562); null for all
    limit : int
        Max motifs to return (1-100, default 10)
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
            "peaks_accession": peaks_accession,
            "factor": factor,
            "cell_type": cell_type,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "FactorBook_get_peak_motifs",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["FactorBook_get_peak_motifs"]
