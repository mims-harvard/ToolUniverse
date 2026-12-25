"""
UCSC_get_encode_cCREs

Get ENCODE4 candidate cis-Regulatory Elements (cCREs) for a genomic region from UCSC Genome Brows...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def UCSC_get_encode_cCREs(
    chrom: str,
    start: int,
    end: int,
    genome: Optional[str] = "hg38",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get ENCODE4 candidate cis-Regulatory Elements (cCREs) for a genomic region from UCSC Genome Brows...

    Parameters
    ----------
    genome : str
        Genome assembly: 'hg38' or 'mm10' (UCSC has this track on no other build).
    chrom : str
        Chromosome name (e.g., 'chr17').
    start : int
        Start position (0-based).
    end : int
        End position (0-based).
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
            "genome": genome,
            "chrom": chrom,
            "start": start,
            "end": end,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "UCSC_get_encode_cCREs",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["UCSC_get_encode_cCREs"]
