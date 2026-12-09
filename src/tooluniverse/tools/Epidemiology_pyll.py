"""
Epidemiology_pyll

Calculate potential years of life lost (PYLL) before a reference age: for each death below the re...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Epidemiology_pyll(
    deaths: list[Any],
    operation: Optional[str] = "pyll",
    reference_age: Optional[float] = 75,
    population: Optional[float] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Calculate potential years of life lost (PYLL) before a reference age: for each death below the re...

    Parameters
    ----------
    operation : str
        Operation type
    deaths : list[Any]
        Deaths by age group, e.g. [{"age_group": "0", "deaths": 40}, {"age_group": "6...
    reference_age : float
        Reference age below which years are counted (default 75)
    population : float
        Population, to also return PYLL per 100,000 (optional)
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
            "deaths": deaths,
            "reference_age": reference_age,
            "population": population,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Epidemiology_pyll",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Epidemiology_pyll"]
