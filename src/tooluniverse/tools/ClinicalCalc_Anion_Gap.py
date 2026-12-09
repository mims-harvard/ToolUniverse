"""
ClinicalCalc_Anion_Gap

Serum anion gap: Na - (Cl + HCO3), mmol/L, with optional albumin correction (+2.5 x (4.0 - albumi...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_Anion_Gap(
    sodium: float,
    chloride: float,
    bicarbonate: float,
    albumin: Optional[float] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Serum anion gap: Na - (Cl + HCO3), mmol/L, with optional albumin correction (+2.5 x (4.0 - albumi...

    Parameters
    ----------
    sodium : float
        Serum sodium in mmol/L.
    chloride : float
        Serum chloride in mmol/L.
    bicarbonate : float
        Serum bicarbonate (HCO3) in mmol/L.
    albumin : float
        Serum albumin in g/dL (optional; enables albumin-corrected anion gap).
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
            "sodium": sodium,
            "chloride": chloride,
            "bicarbonate": bicarbonate,
            "albumin": albumin,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_Anion_Gap",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_Anion_Gap"]
