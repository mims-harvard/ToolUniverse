"""
Epidemiology_attributable

Attributable fractions from a relative risk. Always returns the attributable fraction in the expo...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Epidemiology_attributable(
    relative_risk: float,
    operation: Optional[str] = "attributable",
    exposure_prevalence: Optional[float] = None,
    proportion_cases_exposed: Optional[float] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Attributable fractions from a relative risk. Always returns the attributable fraction in the expo...

    Parameters
    ----------
    operation : str
        Operation type
    relative_risk : float
        Relative risk (or rate ratio) of the outcome for exposed vs unexposed; must b...
    exposure_prevalence : float
        Population prevalence of the exposure, Pe in [0,1], for Levin's PAF
    proportion_cases_exposed : float
        Proportion of cases that were exposed, pc in [0,1], for Miettinen's PAF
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
            "relative_risk": relative_risk,
            "exposure_prevalence": exposure_prevalence,
            "proportion_cases_exposed": proportion_cases_exposed,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Epidemiology_attributable",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Epidemiology_attributable"]
