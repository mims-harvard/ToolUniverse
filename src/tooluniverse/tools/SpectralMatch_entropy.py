"""
SpectralMatch_entropy

Spectral entropy similarity between two MS/MS spectra (Li et al., Nature Methods 2021), computed ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def SpectralMatch_entropy(
    spectrum1: list[Any],
    spectrum2: list[Any],
    operation: Optional[str] = "entropy",
    tolerance: Optional[float] = None,
    tolerance_ppm: Optional[float] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Spectral entropy similarity between two MS/MS spectra (Li et al., Nature Methods 2021), computed ...

    Parameters
    ----------
    operation : str
        Operation type
    spectrum1 : list[Any]
        First spectrum as a list of [m/z, intensity] peaks.
    spectrum2 : list[Any]
        Second spectrum as a list of [m/z, intensity] peaks.
    tolerance : float
        Peak-match tolerance in Da (default 0.02).
    tolerance_ppm : float
        Peak-match tolerance in ppm (overrides tolerance when given).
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
            "spectrum1": spectrum1,
            "spectrum2": spectrum2,
            "tolerance": tolerance,
            "tolerance_ppm": tolerance_ppm,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "SpectralMatch_entropy",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["SpectralMatch_entropy"]
