"""
ClinicalCalc_Cockcroft_Gault

Cockcroft-Gault creatinine clearance (CrCl, mL/min) for FDA renal drug dosing. Inputs: age, weigh...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_Cockcroft_Gault(
    age: float,
    weight_kg: float,
    creatinine: float,
    sex: Optional[str] = None,
    female: Optional[bool] = None,
    height_cm: Optional[float] = None,
    creatinine_unit: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Cockcroft-Gault creatinine clearance (CrCl, mL/min) for FDA renal drug dosing. Inputs: age, weigh...

    Parameters
    ----------
    age : float
        Patient age in years (>0; validated in adults 18-100).
    weight_kg : float
        Actual body weight in kilograms (>0).
    creatinine : float
        Serum creatinine in mg/dL (>0).
    sex : str
        Biological sex: 'female'/'f' or 'male'/'m' (case-insensitive). Preferred over...
    female : bool
        Female sex boolean (equivalent to sex='female').
    height_cm : float
        Optional height in cm to compute Devine ideal body weight (IBW) and adjusted ...
    creatinine_unit : str
        Unit of 'creatinine': 'mg/dL' (default) or 'umol/L'. The value is converted b...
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
            "weight_kg": weight_kg,
            "creatinine": creatinine,
            "sex": sex,
            "female": female,
            "height_cm": height_cm,
            "creatinine_unit": creatinine_unit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_Cockcroft_Gault",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_Cockcroft_Gault"]
