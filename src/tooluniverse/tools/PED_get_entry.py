"""
PED_get_entry

Get full metadata for a Protein Ensemble Database (PED) entry by its PED ID (e.g. 'PED00001'). Re...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PED_get_entry(
    ped_id: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get full metadata for a Protein Ensemble Database (PED) entry by its PED ID (e.g. 'PED00001'). Re...

    Parameters
    ----------
    ped_id : str
        PED entry identifier, e.g. 'PED00001'.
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
    _args = {k: v for k, v in {"ped_id": ped_id}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "PED_get_entry",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PED_get_entry"]
