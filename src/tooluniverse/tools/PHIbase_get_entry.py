"""
PHIbase_get_entry

Fetch all PHI-base (Pathogen-Host Interactions database) records for a single PHI-base accession....
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PHIbase_get_entry(
    phi_base_id: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Fetch all PHI-base (Pathogen-Host Interactions database) records for a single PHI-base accession....

    Parameters
    ----------
    phi_base_id : str
        PHI-base accession (e.g. 'PHI:553'); 'phi:553' or '553' are also accepted.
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
    _args = {k: v for k, v in {"phi_base_id": phi_base_id}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "PHIbase_get_entry",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PHIbase_get_entry"]
