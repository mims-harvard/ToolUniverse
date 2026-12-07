"""
Disbiome_search_experiments

Search Disbiome for published microbe-disease association experiments, filtered by disease and/or...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Disbiome_search_experiments(
    operation: Optional[str] = None,
    disease: Optional[str] = None,
    organism: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search Disbiome for published microbe-disease association experiments, filtered by disease and/or...

    Parameters
    ----------
    operation : str
        Operation (fixed).
    disease : str
        Disease name to match, e.g. 'Autism', 'Crohn's Disease'. Use Disbiome_list_di...
    organism : str
        Organism/taxon name to match, e.g. 'Lactobacillus'. Use Disbiome_list_organis...
    limit : int
        Max experiments to return (default 50).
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
            "disease": disease,
            "organism": organism,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Disbiome_search_experiments",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Disbiome_search_experiments"]
