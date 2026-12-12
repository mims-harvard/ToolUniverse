"""
IAEA_get_nuclear_levels

Get the evaluated excited-state nuclear level scheme of a nuclide from the IAEA Nuclear Data Serv...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def IAEA_get_nuclear_levels(
    nuclide: str,
    max_records: Optional[int] = 100,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the evaluated excited-state nuclear level scheme of a nuclide from the IAEA Nuclear Data Serv...

    Parameters
    ----------
    nuclide : str
        Nuclide label, e.g. '12C', 'Co-60', '56Fe', '180Ta'.
    max_records : int
        Maximum levels to return (default 100), ordered from the ground state upward....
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
        for k, v in {"nuclide": nuclide, "max_records": max_records}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "IAEA_get_nuclear_levels",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["IAEA_get_nuclear_levels"]
