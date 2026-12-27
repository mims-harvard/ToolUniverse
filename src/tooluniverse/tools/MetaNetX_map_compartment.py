"""
MetaNetX_map_compartment

Reconcile a subcellular compartment identifier across databases via MetaNetX/MNXref. Accepts an M...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def MetaNetX_map_compartment(
    query: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Reconcile a subcellular compartment identifier across databases via MetaNetX/MNXref. Accepts an M...

    Parameters
    ----------
    query : str
        A single compartment id. MNXref form (e.g. 'MNXC3' = cytoplasm) or a prefixed...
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
    _args = {k: v for k, v in {"query": query}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "MetaNetX_map_compartment",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["MetaNetX_map_compartment"]
