"""
ClinicalCalc_QTc

Heart-rate-corrected QT interval, ms. Reports Bazett (QT/sqrt(RR)) and Fridericia (QT/RR^(1/3)); ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_QTc(
    qt_interval_ms: float,
    heart_rate: float,
    sex: Optional[str] = None,
    female: Optional[bool] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Heart-rate-corrected QT interval, ms. Reports Bazett (QT/sqrt(RR)) and Fridericia (QT/RR^(1/3)); ...

    Parameters
    ----------
    qt_interval_ms : float
        Measured QT interval in milliseconds, e.g. 400 (not 0.4 s).
    heart_rate : float
        Heart rate in beats per minute.
    sex : str
        Biological sex 'male'/'female' (sets the prolongation threshold).
    female : bool
        Female sex boolean (alternative to sex).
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
            "qt_interval_ms": qt_interval_ms,
            "heart_rate": heart_rate,
            "sex": sex,
            "female": female,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_QTc",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_QTc"]
