"""
Epidemiology_association

Measures of association from a 2x2 study table (cohort or case-control). Rows are exposure (expos...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Epidemiology_association(
    exposed_cases: float,
    exposed_noncases: float,
    unexposed_cases: float,
    unexposed_noncases: float,
    operation: Optional[str] = "association",
    confidence: Optional[float] = 0.95,
    continuity_correction: Optional[bool] = True,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Measures of association from a 2x2 study table (cohort or case-control). Rows are exposure (expos...

    Parameters
    ----------
    operation : str
        Operation type
    exposed_cases : float
        Cell a: exposed subjects with the outcome
    exposed_noncases : float
        Cell b: exposed subjects without the outcome
    unexposed_cases : float
        Cell c: unexposed subjects with the outcome
    unexposed_noncases : float
        Cell d: unexposed subjects without the outcome
    confidence : float
        Confidence level for the intervals (default 0.95)
    continuity_correction : bool
        Add 0.5 to every cell when one cell is 0, for the ratio measures (default true)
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
            "exposed_cases": exposed_cases,
            "exposed_noncases": exposed_noncases,
            "unexposed_cases": unexposed_cases,
            "unexposed_noncases": unexposed_noncases,
            "confidence": confidence,
            "continuity_correction": continuity_correction,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Epidemiology_association",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Epidemiology_association"]
