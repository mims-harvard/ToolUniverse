"""
ClinicalCalc_MELD_Na

MELD-Na score (UNOS/OPTN 2016): 90-day mortality risk in chronic liver disease. It set US liver a...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_MELD_Na(
    creatinine: float,
    bilirubin: float,
    inr: float,
    sodium: float,
    dialysis: Optional[bool] = None,
    creatinine_unit: Optional[str] = None,
    bilirubin_unit: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    MELD-Na score (UNOS/OPTN 2016): 90-day mortality risk in chronic liver disease. It set US liver a...

    Parameters
    ----------
    creatinine : float
        Serum creatinine in mg/dL (bounded 1.0-4.0; set to 4.0 if on dialysis)
    bilirubin : float
        Total bilirubin in mg/dL (lower-bounded at 1.0)
    inr : float
        INR (lower-bounded at 1.0)
    sodium : float
        Serum sodium in mmol/L. The formula bounds it to 125-137 before use and appli...
    dialysis : bool
        Two or more dialysis sessions in the past week (forces creatinine to 4.0)
    creatinine_unit : str
        Unit of 'creatinine': 'mg/dL' (default) or 'umol/L'. The value is converted b...
    bilirubin_unit : str
        Unit of 'bilirubin': 'mg/dL' (default) or 'umol/L'. The value is converted be...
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
            "creatinine": creatinine,
            "bilirubin": bilirubin,
            "inr": inr,
            "sodium": sodium,
            "dialysis": dialysis,
            "creatinine_unit": creatinine_unit,
            "bilirubin_unit": bilirubin_unit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_MELD_Na",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_MELD_Na"]
