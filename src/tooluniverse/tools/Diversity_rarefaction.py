"""
Diversity_rarefaction

Rarefaction: the expected number of species observed if the sample were subsampled to a smaller n...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Diversity_rarefaction(
    counts: list[Any],
    operation: Optional[str] = "rarefaction",
    depth: Optional[int] = None,
    depths: Optional[list[Any]] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Rarefaction: the expected number of species observed if the sample were subsampled to a smaller n...

    Parameters
    ----------
    operation : str
        Operation type
    counts : list[Any]
        Integer individual counts per species/feature in ONE sample.
    depth : int
        A single subsample size (number of individuals) to rarefy to.
    depths : list[Any]
        A list of subsample sizes to produce a rarefaction curve. Overrides depth.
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
            "counts": counts,
            "depth": depth,
            "depths": depths,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Diversity_rarefaction",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Diversity_rarefaction"]
