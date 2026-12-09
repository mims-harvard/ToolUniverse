"""
ClinicalCalc_MAP

Mean arterial pressure: (SBP + 2 x DBP) / 3. The commonly cited 65 mmHg threshold marks adequate ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_MAP(
    systolic_bp: float,
    diastolic_bp: float,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Mean arterial pressure: (SBP + 2 x DBP) / 3. The commonly cited 65 mmHg threshold marks adequate ...

    Parameters
    ----------
    systolic_bp : float
        Systolic blood pressure in mmHg.
    diastolic_bp : float
        Diastolic blood pressure in mmHg.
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
        for k, v in {"systolic_bp": systolic_bp, "diastolic_bp": diastolic_bp}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_MAP",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_MAP"]
