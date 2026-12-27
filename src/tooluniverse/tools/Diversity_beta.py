"""
Diversity_beta

Beta (between-sample) diversity / dissimilarity. Give two aligned abundance vectors sample1 and s...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Diversity_beta(
    operation: Optional[str] = "beta",
    sample1: Optional[list[Any]] = None,
    sample2: Optional[list[Any]] = None,
    matrix: Optional[list[Any]] = None,
    metric: Optional[str] = "bray_curtis",
    labels: Optional[list[str]] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Beta (between-sample) diversity / dissimilarity. Give two aligned abundance vectors sample1 and s...

    Parameters
    ----------
    operation : str
        Operation type
    sample1 : list[Any]
        Abundance vector for the first sample (pairwise mode).
    sample2 : list[Any]
        Abundance vector for the second sample, same length and species order as samp...
    matrix : list[Any]
        List of sample abundance vectors (all equal length) for a full pairwise dista...
    metric : str
        Distance metric for matrix mode (default bray_curtis).
    labels : list[str]
        Optional sample labels for the distance matrix (matrix mode).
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
            "sample1": sample1,
            "sample2": sample2,
            "matrix": matrix,
            "metric": metric,
            "labels": labels,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Diversity_beta",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Diversity_beta"]
