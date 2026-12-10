"""
Epidemiology_standardize

Age (or any stratum) standardization. method='direct' gives the directly standardized rate = sum(...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Epidemiology_standardize(
    strata: list[Any],
    operation: Optional[str] = "standardize",
    method: Optional[str] = "direct",
    observed: Optional[float] = None,
    confidence: Optional[float] = 0.95,
    per: Optional[float] = 100000,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Age (or any stratum) standardization. method='direct' gives the directly standardized rate = sum(...

    Parameters
    ----------
    operation : str
        Operation type
    method : str
        'direct' standardized rate or 'indirect' SMR
    strata : list[Any]
        Stratum rows. Direct: {stratum, events, population, standard}. Indirect: {str...
    observed : float
        Total observed events for the SMR (indirect); defaults to the sum of stratum ...
    confidence : float
        Confidence level for the interval (default 0.95)
    per : float
        Rate base: rates are expressed and read per this many persons (default 100000)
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
            "method": method,
            "strata": strata,
            "observed": observed,
            "confidence": confidence,
            "per": per,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Epidemiology_standardize",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Epidemiology_standardize"]
