"""
PowerAnalysis_survival

Power or required number of events for a two-arm log-rank (survival) comparison, by Schoenfeld's ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PowerAnalysis_survival(
    hazard_ratio: float,
    operation: Optional[str] = "survival",
    events: Optional[float] = None,
    allocation_proportion: Optional[float] = 0.5,
    event_probability: Optional[float] = None,
    alpha: Optional[float] = 0.05,
    sides: Optional[int] = 2,
    power: Optional[float] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Power or required number of events for a two-arm log-rank (survival) comparison, by Schoenfeld's ...

    Parameters
    ----------
    operation : str
        Operation type
    hazard_ratio : float
        Hazard ratio between arms (>0, != 1)
    events : float
        Total number of events; give this to compute power (omit to solve for events ...
    allocation_proportion : float
        Fraction allocated to arm 1 (default 0.5 for 1:1)
    event_probability : float
        Expected fraction of subjects who have the event, to convert required events ...
    alpha : float
        Significance level (type-I error), default 0.05
    sides : int
        1- or 2-sided test (default 2)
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
            "hazard_ratio": hazard_ratio,
            "events": events,
            "allocation_proportion": allocation_proportion,
            "event_probability": event_probability,
            "alpha": alpha,
            "sides": sides,
            "power": power,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PowerAnalysis_survival",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PowerAnalysis_survival"]
