"""
IAEA_get_fission_yields

Get neutron-induced fission product yields for a fissionable nuclide from the IAEA Nuclear Data S...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def IAEA_get_fission_yields(
    parent: str,
    yield_type: Optional[str] = "cumulative",
    max_records: Optional[int] = 100,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get neutron-induced fission product yields for a fissionable nuclide from the IAEA Nuclear Data S...

    Parameters
    ----------
    parent : str
        Fissioning parent nuclide label, e.g. '235U', 'U-238', '239Pu', '232Th', '241...
    yield_type : str
        'cumulative' (fission + decay feeding) or 'independent' (directly produced).
    max_records : int
        Maximum fission-product records to return (default 100). total_available repo...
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
            "parent": parent,
            "yield_type": yield_type,
            "max_records": max_records,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "IAEA_get_fission_yields",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["IAEA_get_fission_yields"]
