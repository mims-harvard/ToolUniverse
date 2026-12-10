"""
PowerAnalysis_two_means

Power or required sample size for comparing two independent group means (1:1 allocation). Give th...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PowerAnalysis_two_means(
    operation: Optional[str] = "two_means",
    effect_size: Optional[float] = None,
    mean_difference: Optional[float] = None,
    sd: Optional[float] = None,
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
    Power or required sample size for comparing two independent group means (1:1 allocation). Give th...

    Parameters
    ----------
    operation : str
        Operation type
    effect_size : float
        Standardized effect size Cohen's d = mean_difference / sd
    mean_difference : float
        Difference in means (alternative to effect_size, with sd)
    sd : float
        Common standard deviation (with mean_difference)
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
            "effect_size": effect_size,
            "mean_difference": mean_difference,
            "sd": sd,
            "alpha": alpha,
            "sides": sides,
            "n": n,
            "power": power,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PowerAnalysis_two_means",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PowerAnalysis_two_means"]
