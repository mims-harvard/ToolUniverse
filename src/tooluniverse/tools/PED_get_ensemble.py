"""
PED_get_ensemble

Get one conformational ensemble from a Protein Ensemble Database (PED) entry by PED ID and ensemb...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PED_get_ensemble(
    ped_id: str,
    ensemble_id: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get one conformational ensemble from a Protein Ensemble Database (PED) entry by PED ID and ensemb...

    Parameters
    ----------
    ped_id : str
        PED entry identifier, e.g. 'PED00001'.
    ensemble_id : str
        Ensemble identifier within the entry, e.g. 'e001'.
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
        for k, v in {"ped_id": ped_id, "ensemble_id": ensemble_id}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PED_get_ensemble",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PED_get_ensemble"]
