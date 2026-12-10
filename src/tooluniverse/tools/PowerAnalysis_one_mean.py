"""
PowerAnalysis_one_mean

Power or required sample size for one mean vs a reference value (one-sample test). Give the effec...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PowerAnalysis_one_mean(
    operation: Optional[str] = "one_mean",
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
    Power or required sample size for one mean vs a reference value (one-sample test). Give the effec...

    Parameters
    ----------
    operation : str
        Operation type
    effect_size : float
        Standardized effect size d = (mean - reference) / sd
    mean_difference : float
        Mean minus the reference value (alternative to effect_size, with sd)
    sd : float
        Standard deviation (with mean_difference)
    alpha : float
        Significance level (type-I error), default 0.05
    sides : int
        1- or 2-sided test (default 2)
    n : float
        Sample size; give this to compute power (omit to solve for n from power)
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
            "name": "PowerAnalysis_one_mean",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PowerAnalysis_one_mean"]
