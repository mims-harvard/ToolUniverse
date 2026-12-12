"""
IAEA_get_nuclide_ground_state

Get evaluated ground-state nuclear properties for a single nuclide from the IAEA Nuclear Data Ser...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def IAEA_get_nuclide_ground_state(
    nuclide: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get evaluated ground-state nuclear properties for a single nuclide from the IAEA Nuclear Data Ser...

    Parameters
    ----------
    nuclide : str
        Nuclide label as mass number + element symbol in any common order, e.g. '60Co...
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
    _args = {k: v for k, v in {"nuclide": nuclide}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "IAEA_get_nuclide_ground_state",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["IAEA_get_nuclide_ground_state"]
