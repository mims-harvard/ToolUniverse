"""
HealthEcon_icer

Cost-effectiveness efficiency frontier across competing strategies. Give strategies as a list of ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def HealthEcon_icer(
    strategies: list[Any],
    operation: Optional[str] = "icer",
    wtp: Optional[float] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Cost-effectiveness efficiency frontier across competing strategies. Give strategies as a list of ...

    Parameters
    ----------
    operation : str
        Operation type
    strategies : list[Any]
        Competing strategies, each with a cost and a health effect (e.g. QALYs).
    wtp : float
        Optional willingness-to-pay per unit of effect; triggers net monetary benefit...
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
            "wtp": wtp,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "HealthEcon_icer",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["HealthEcon_icer"]
