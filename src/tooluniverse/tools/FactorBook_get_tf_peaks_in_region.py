"""
FactorBook_get_tf_peaks_in_region

Retrieve transcription factor (TF) ChIP-seq binding peaks overlapping a genomic interval from Fac...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def FactorBook_get_tf_peaks_in_region(
    chrom: str,
    start: int,
    end: int,
    operation: Optional[str] = "get_tf_peaks_in_region",
    target: Optional[str] = None,
    biosample: Optional[str] = None,
    assembly: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve transcription factor (TF) ChIP-seq binding peaks overlapping a genomic interval from Fac...

    Parameters
    ----------
    operation : str
        Operation (fixed)
    chrom : str
        Chromosome, e.g. 'chr1'
    start : int
        Interval start (0-based), e.g. 1000000
    end : int
        Interval end, must be > start, e.g. 1300000
    target : str
        Restrict to a TF/factor name (e.g. CTCF); null for all factors
    biosample : str
        Restrict to a biosample/cell type (e.g. K562); null for all
    assembly : str
        Genome assembly: GRCh38 (default) or mm10
    limit : int
        Max peaks to return (1-1000, default 100)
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
            "chrom": chrom,
            "start": start,
            "end": end,
            "target": target,
            "biosample": biosample,
            "assembly": assembly,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "FactorBook_get_tf_peaks_in_region",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["FactorBook_get_tf_peaks_in_region"]
