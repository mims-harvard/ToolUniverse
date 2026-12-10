"""
Epidemiology_stratified

Mantel-Haenszel stratified analysis: a confounder-adjusted odds ratio and risk ratio pooled acros...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Epidemiology_stratified(
    strata: list[Any],
    operation: Optional[str] = "stratified",
    confidence: Optional[float] = 0.95,
    continuity_correction: Optional[bool] = True,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Mantel-Haenszel stratified analysis: a confounder-adjusted odds ratio and risk ratio pooled acros...

    Parameters
    ----------
    operation : str
        Operation type
    strata : list[Any]
        One 2x2 table per stratum, e.g. [{"stratum":"age<50","exposed_cases":10,"expo...
    confidence : float
        Confidence level for the intervals (default 0.95)
    continuity_correction : bool
        Apply the 0.5 continuity correction to the Mantel-Haenszel chi-square (defaul...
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
            "strata": strata,
            "confidence": confidence,
            "continuity_correction": continuity_correction,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Epidemiology_stratified",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Epidemiology_stratified"]
