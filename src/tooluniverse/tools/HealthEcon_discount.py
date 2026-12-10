"""
HealthEcon_discount

Present value of a stream of future costs or health effects: PV = sum of cashflows[t] / (1+rate)^...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def HealthEcon_discount(
    cashflows: list[Any],
    rate: float,
    operation: Optional[str] = "discount",
    first_period: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Present value of a stream of future costs or health effects: PV = sum of cashflows[t] / (1+rate)^...

    Parameters
    ----------
    operation : str
        Operation type
    cashflows : list[Any]
        Costs or effects, one per period in time order.
    rate : float
        Per-period discount rate, e.g. 0.03 for 3%.
    first_period : int
        0 if the first flow occurs now (t=0), 1 if at the end of the first period. De...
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
            "cashflows": cashflows,
            "rate": rate,
            "first_period": first_period,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "HealthEcon_discount",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["HealthEcon_discount"]
