"""
MedicaidNADAC_get_acquisition_cost

Get the pharmacy acquisition cost of a US drug product from Medicaid NADAC (National Average Drug...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def MedicaidNADAC_get_acquisition_cost(
    drug: Optional[str] = None,
    ndc: Optional[str] = None,
    year: Optional[int] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the pharmacy acquisition cost of a US drug product from Medicaid NADAC (National Average Drug...

    Parameters
    ----------
    drug : str
        Drug-name substring matched case-insensitively against the NDC description (b...
    ndc : str
        Exact 11-digit National Drug Code with no dashes, e.g. '60290004104'. Alterna...
    year : int
        NADAC publication year (2013-present). Default: latest available year.
    limit : int
        Maximum distinct NDCs to return (1-200). Default 50.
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
        for k, v in {"drug": drug, "ndc": ndc, "year": year, "limit": limit}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "MedicaidNADAC_get_acquisition_cost",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["MedicaidNADAC_get_acquisition_cost"]
