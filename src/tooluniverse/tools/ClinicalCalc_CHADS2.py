"""
ClinicalCalc_CHADS2

CHADS2 stroke risk in atrial fibrillation (Gage 2001): CHF, hypertension, age>=75, diabetes (1 ea...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_CHADS2(
    age: float,
    chf: Optional[bool] = None,
    hypertension: Optional[bool] = None,
    diabetes: Optional[bool] = None,
    stroke_history: Optional[bool] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    CHADS2 stroke risk in atrial fibrillation (Gage 2001): CHF, hypertension, age>=75, diabetes (1 ea...

    Parameters
    ----------
    age : float
        Patient age in years.
    chf : bool
        Congestive heart failure.
    hypertension : bool
        History of hypertension.
    diabetes : bool
        Diabetes mellitus.
    stroke_history : bool
        Prior stroke, TIA, or thromboembolism.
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
            "age": age,
            "chf": chf,
            "hypertension": hypertension,
            "diabetes": diabetes,
            "stroke_history": stroke_history,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_CHADS2",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_CHADS2"]
