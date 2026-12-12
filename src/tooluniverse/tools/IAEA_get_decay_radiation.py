"""
IAEA_get_decay_radiation

Get the discrete decay radiation emitted by a radionuclide from the IAEA Nuclear Data Services Li...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def IAEA_get_decay_radiation(
    nuclide: str,
    rad_type: Optional[str] = "g",
    max_records: Optional[int] = 100,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the discrete decay radiation emitted by a radionuclide from the IAEA Nuclear Data Services Li...

    Parameters
    ----------
    nuclide : str
        Radionuclide label, e.g. '60Co', 'Cs-137', '241Am', '99mTc'.
    rad_type : str
        Radiation type. Accepts codes g/bm/bp/a/e/x or aliases gamma, beta-, beta+ (o...
    max_records : int
        Maximum records to return (default 100). total_available reports the full cou...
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
            "nuclide": nuclide,
            "rad_type": rad_type,
            "max_records": max_records,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "IAEA_get_decay_radiation",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["IAEA_get_decay_radiation"]
