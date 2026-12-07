"""
NeuPrint_find_neurons

Find neurons in a neuPrint connectome dataset by cell type, instance name substring and/or recons...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def NeuPrint_find_neurons(
    dataset: str,
    type_: Optional[str] = None,
    name: Optional[str] = None,
    status: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Find neurons in a neuPrint connectome dataset by cell type, instance name substring and/or recons...

    Parameters
    ----------
    dataset : str
        neuPrint dataset name and version from NeuPrint_list_datasets, e.g. 'hemibrai...
    type_ : str
        Exact cell type to match, e.g. 'EPG' or 'MBON01'.
    name : str
        Substring to match against the neuron instance name, e.g. 'PEN'.
    status : str
        Reconstruction status to match, e.g. 'Traced' or 'Roughly traced'.
    limit : int
        Maximum neurons to return (default 50, max 500).
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    list[Any] | dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {
            "dataset": dataset,
            "type": type_,
            "name": name,
            "status": status,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "NeuPrint_find_neurons",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["NeuPrint_find_neurons"]
