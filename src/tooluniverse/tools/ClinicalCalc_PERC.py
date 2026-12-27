"""
ClinicalCalc_PERC

PERC rule for pulmonary embolism rule-out (Kline 2004): 8 criteria. PE can be excluded without fu...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_PERC(
    age: float,
    heart_rate: float,
    oxygen_saturation: float,
    unilateral_leg_swelling: Optional[bool] = None,
    hemoptysis: Optional[bool] = None,
    recent_surgery_or_trauma: Optional[bool] = None,
    prior_vte: Optional[bool] = None,
    exogenous_estrogen: Optional[bool] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    PERC rule for pulmonary embolism rule-out (Kline 2004): 8 criteria. PE can be excluded without fu...

    Parameters
    ----------
    age : float
        Patient age in years (criterion: >=50).
    heart_rate : float
        Heart rate in bpm (criterion: >=100).
    oxygen_saturation : float
        Oxygen saturation in percent on room air, e.g. 97 (not 0.97) (criterion: <95).
    unilateral_leg_swelling : bool
        Unilateral leg swelling.
    hemoptysis : bool
        Hemoptysis.
    recent_surgery_or_trauma : bool
        Surgery or trauma requiring hospitalization in the past 4 weeks.
    prior_vte : bool
        Prior venous thromboembolism (DVT or PE).
    exogenous_estrogen : bool
        Current exogenous estrogen use.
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
            "heart_rate": heart_rate,
            "oxygen_saturation": oxygen_saturation,
            "unilateral_leg_swelling": unilateral_leg_swelling,
            "hemoptysis": hemoptysis,
            "recent_surgery_or_trauma": recent_surgery_or_trauma,
            "prior_vte": prior_vte,
            "exogenous_estrogen": exogenous_estrogen,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_PERC",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_PERC"]
