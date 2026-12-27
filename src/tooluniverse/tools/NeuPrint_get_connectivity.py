"""
NeuPrint_get_connectivity

Get the synaptic partners of a neuron in a neuPrint connectome dataset: the downstream neurons it...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def NeuPrint_get_connectivity(
    dataset: str,
    body_id: int,
    direction: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the synaptic partners of a neuron in a neuPrint connectome dataset: the downstream neurons it...

    Parameters
    ----------
    dataset : str
        neuPrint dataset name and version from NeuPrint_list_datasets, e.g. 'hemibrai...
    body_id : int
        Neuron body ID from NeuPrint_find_neurons, e.g. 1700946756.
    direction : str
        Which partners to return: 'downstream' (default, targets), 'upstream' (source...
    limit : int
        Maximum partners per direction (default 50, max 500).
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
            "dataset": dataset,
            "body_id": body_id,
            "direction": direction,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "NeuPrint_get_connectivity",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["NeuPrint_get_connectivity"]
