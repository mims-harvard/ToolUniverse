"""
HealthEcon_psa

Probabilistic sensitivity analysis (PSA): Monte-Carlo propagation of parameter uncertainty into t...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def HealthEcon_psa(
    strategies: list[Any],
    operation: Optional[str] = "psa",
    wtp_values: Optional[list[Any]] = None,
    wtp_range: Optional[dict[str, Any]] = None,
    wtp: Optional[float] = None,
    baseline: Optional[str] = None,
    iterations: Optional[int] = 1000,
    seed: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Probabilistic sensitivity analysis (PSA): Monte-Carlo propagation of parameter uncertainty into t...

    Parameters
    ----------
    operation : str
        Operation type
    strategies : list[Any]
        Competing strategies, each with a cost and a health effect (e.g. QALYs) given...
    wtp_values : list[Any]
        Willingness-to-pay thresholds to evaluate for the CEAC and EVPI curve.
    wtp_range : dict[str, Any]
        Alternative to wtp_values: generate the threshold grid from min to max in ste...
    wtp : float
        A single willingness-to-pay threshold for per-strategy NMB credible intervals...
    baseline : str
        Name of the comparator strategy for the incremental-NMB distribution at the s...
    iterations : int
        Number of Monte-Carlo iterations (default 1000, max 100000).
    seed : int
        Random seed for reproducible draws. Omit for a fresh random stream.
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
            "strategies": strategies,
            "wtp_values": wtp_values,
            "wtp_range": wtp_range,
            "wtp": wtp,
            "baseline": baseline,
            "iterations": iterations,
            "seed": seed,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "HealthEcon_psa",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["HealthEcon_psa"]
