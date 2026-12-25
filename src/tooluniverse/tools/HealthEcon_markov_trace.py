"""
HealthEcon_markov_trace

Run a cohort Markov model and return total discounted cost and QALYs. Supply transition_matrix (s...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def HealthEcon_markov_trace(
    transition_matrix: list[Any],
    initial: list[Any],
    state_costs: list[Any],
    state_utilities: list[Any],
    cycles: int,
    operation: Optional[str] = "markov_trace",
    discount_rate: Optional[float] = None,
    discount_rate_cost: Optional[float] = None,
    discount_rate_effect: Optional[float] = None,
    cycle_length_years: Optional[float] = None,
    half_cycle_correction: Optional[bool] = None,
    return_trace: Optional[bool] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Run a cohort Markov model and return total discounted cost and QALYs. Supply transition_matrix (s...

    Parameters
    ----------
    operation : str
        Operation type
    transition_matrix : list[Any]
        Square matrix of per-cycle transition probabilities; each row must sum to 1.
    initial : list[Any]
        Initial state distribution (normalized to a cohort of size 1).
    state_costs : list[Any]
        Cost incurred per cycle in each state (not scaled by cycle_length_years).
    state_utilities : list[Any]
        Utility of each state as an annual weight (0-1). It is multiplied by cycle_le...
    cycles : int
        Number of cycles (time horizon).
    discount_rate : float
        Per-year discount rate applied to both cost and effect unless overridden (def...
    discount_rate_cost : float
        Per-year discount rate for costs (overrides discount_rate).
    discount_rate_effect : float
        Per-year discount rate for effects (overrides discount_rate).
    cycle_length_years : float
        Length of one cycle in years (default 1).
    half_cycle_correction : bool
        Trapezoidal half-cycle correction: averages the membership at the start and t...
    return_trace : bool
        Include the per-cycle state membership, cost and QALY.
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
            "transition_matrix": transition_matrix,
            "initial": initial,
            "state_costs": state_costs,
            "state_utilities": state_utilities,
            "cycles": cycles,
            "discount_rate": discount_rate,
            "discount_rate_cost": discount_rate_cost,
            "discount_rate_effect": discount_rate_effect,
            "cycle_length_years": cycle_length_years,
            "half_cycle_correction": half_cycle_correction,
            "return_trace": return_trace,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "HealthEcon_markov_trace",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["HealthEcon_markov_trace"]
