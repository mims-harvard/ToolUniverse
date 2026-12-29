"""
ClinicalCalc_FIB4

FIB-4 index for hepatic fibrosis (Sterling 2006): (age x AST) / (platelets x sqrt(ALT)). Determin...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_FIB4(
    age: float,
    ast: float,
    alt: float,
    platelets: float,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    FIB-4 index for hepatic fibrosis (Sterling 2006): (age x AST) / (platelets x sqrt(ALT)). Determin...

    Parameters
    ----------
    age : float
        Patient age in years.
    ast : float
        Aspartate aminotransferase (AST) in U/L.
    alt : float
        Alanine aminotransferase (ALT) in U/L.
    platelets : float
        Platelet count in 10^9/L (x1000/uL): 150000 per uL is 150.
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
        for k, v in {"age": age, "ast": ast, "alt": alt, "platelets": platelets}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_FIB4",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_FIB4"]
