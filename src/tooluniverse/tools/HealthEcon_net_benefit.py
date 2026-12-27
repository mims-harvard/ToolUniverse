"""
HealthEcon_net_benefit

Net monetary benefit (NMB = wtp*effect - cost) and net health benefit (NHB = effect - cost/wtp) f...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def HealthEcon_net_benefit(
    cost: float,
    effect: float,
    wtp: float,
    operation: Optional[str] = "net_benefit",
    comparator_cost: Optional[float] = None,
    comparator_effect: Optional[float] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Net monetary benefit (NMB = wtp*effect - cost) and net health benefit (NHB = effect - cost/wtp) f...

    Parameters
    ----------
    operation : str
        Operation type
    cost : float
        Cost of the strategy.
    effect : float
        Health effect of the strategy (e.g. QALYs).
    wtp : float
        Willingness-to-pay per unit of effect (threshold, > 0).
    comparator_cost : float
        Optional comparator cost for an incremental analysis.
    comparator_effect : float
        Optional comparator effect for an incremental analysis.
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
            "cost": cost,
            "effect": effect,
            "wtp": wtp,
            "comparator_cost": comparator_cost,
            "comparator_effect": comparator_effect,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "HealthEcon_net_benefit",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["HealthEcon_net_benefit"]
