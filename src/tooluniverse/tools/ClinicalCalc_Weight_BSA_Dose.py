"""
ClinicalCalc_Weight_BSA_Dose

Pure arithmetic weight-based (mg/kg) or Mosteller BSA-based (mg/m^2) dose calculator for neonatal...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_Weight_BSA_Dose(
    weight_kg: float,
    interval_hours: float,
    dose_per_kg: Optional[float] = None,
    dose_per_m2: Optional[float] = None,
    height_cm: Optional[float] = None,
    max_single_dose: Optional[float] = None,
    max_daily_dose: Optional[float] = None,
    dose_unit: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Pure arithmetic weight-based (mg/kg) or Mosteller BSA-based (mg/m^2) dose calculator for neonatal...

    Parameters
    ----------
    weight_kg : float
        Patient body weight in kg (0.2-600; supports preterm neonates through adults).
    interval_hours : float
        Dosing interval in hours (e.g., 6, 8, 12, 24, 36, 48). Must be > 0.
    dose_per_kg : float
        Dose per kg per administration (e.g., 5.0 for 5 mg/kg/dose). Mutually exclusi...
    dose_per_m2 : float
        Dose per m^2 BSA per administration (requires height_cm). Mutually exclusive ...
    height_cm : float
        Patient height/length in cm (required when using dose_per_m2 for Mosteller BSA).
    max_single_dose : float
        Optional caller-supplied maximum single dose cap in the same dose_unit.
    max_daily_dose : float
        Optional caller-supplied maximum dose in any 24 hours, in the same dose_unit....
    dose_unit : str
        Unit label for the dose (default 'mg'; e.g., 'mg', 'mcg', 'units').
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
            "weight_kg": weight_kg,
            "interval_hours": interval_hours,
            "dose_per_kg": dose_per_kg,
            "dose_per_m2": dose_per_m2,
            "height_cm": height_cm,
            "max_single_dose": max_single_dose,
            "max_daily_dose": max_daily_dose,
            "dose_unit": dose_unit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_Weight_BSA_Dose",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_Weight_BSA_Dose"]
