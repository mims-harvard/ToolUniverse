"""
ClinicalCalc_Corrected_Calcium

Albumin-corrected total calcium (Payne 1973): measured_Ca + 0.8 x (4.0 - albumin), in mg/dL. Corr...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_Corrected_Calcium(
    calcium: float,
    albumin: float,
    albumin_unit: Optional[str] = None,
    calcium_unit: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Albumin-corrected total calcium (Payne 1973): measured_Ca + 0.8 x (4.0 - albumin), in mg/dL. Corr...

    Parameters
    ----------
    calcium : float
        Measured total serum calcium in mg/dL.
    albumin : float
        Serum albumin in g/dL.
    albumin_unit : str
        Unit of 'albumin': 'g/dL' (default) or 'g/L'. The value is converted before u...
    calcium_unit : str
        Unit of 'calcium': 'mg/dL' (default) or 'mmol/L'. The value is converted befo...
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
            "calcium": calcium,
            "albumin": albumin,
            "albumin_unit": albumin_unit,
            "calcium_unit": calcium_unit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_Corrected_Calcium",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_Corrected_Calcium"]
