"""
ClinicalCalc_APRI

AST-to-Platelet Ratio Index for hepatic fibrosis (Wai 2003): (AST / AST_upper_limit_normal) / pla...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_APRI(
    ast: float,
    platelets: float,
    ast_upper_limit_normal: Optional[float] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    AST-to-Platelet Ratio Index for hepatic fibrosis (Wai 2003): (AST / AST_upper_limit_normal) / pla...

    Parameters
    ----------
    ast : float
        Aspartate aminotransferase (AST) in U/L.
    platelets : float
        Platelet count in 10^9/L (x1000/uL): 150000 per uL is 150.
    ast_upper_limit_normal : float
        Your lab's AST upper limit of normal in U/L (default 40 if omitted).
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
            "ast": ast,
            "platelets": platelets,
            "ast_upper_limit_normal": ast_upper_limit_normal,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_APRI",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_APRI"]
