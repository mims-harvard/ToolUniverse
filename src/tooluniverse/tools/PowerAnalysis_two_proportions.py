"""
PowerAnalysis_two_proportions

Power or required sample size for comparing two independent proportions (1:1 allocation), e.g. ev...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PowerAnalysis_two_proportions(
    p1: float,
    p2: float,
    operation: Optional[str] = "two_proportions",
    alpha: Optional[float] = 0.05,
    sides: Optional[int] = 2,
    n: Optional[float] = None,
    power: Optional[float] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Power or required sample size for comparing two independent proportions (1:1 allocation), e.g. ev...

    Parameters
    ----------
    operation : str
        Operation type
    p1 : float
        Proportion in group 1 (0-1)
    p2 : float
        Proportion in group 2 (0-1)
    alpha : float
        Significance level (type-I error), default 0.05
    sides : int
        1- or 2-sided test (default 2)
    n : float
        Sample size per group; give this to compute power (omit to solve for n from p...
    power : float
        Desired power in (0,1); give this to compute the required sample size (omit t...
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
            "p1": p1,
            "p2": p2,
            "alpha": alpha,
            "sides": sides,
            "n": n,
            "power": power,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PowerAnalysis_two_proportions",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PowerAnalysis_two_proportions"]
