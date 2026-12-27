"""
OpenTargets_get_associated_phenotypes_by_disease_efoId

Find the HPO phenotypes (clinical signs and symptoms) annotated to a disease. `phenotypes.count` ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenTargets_get_associated_phenotypes_by_disease_efoId(
    efoId: str,
    size: Optional[int] = 250,
    index: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Find the HPO phenotypes (clinical signs and symptoms) annotated to a disease. `phenotypes.count` ...

    Parameters
    ----------
    efoId : str
        The efoId of a disease or phenotype.
    size : int
        Phenotypes per page (default 250, max 3000).
    index : int
        Zero-based page index (default 0).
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
        for k, v in {"efoId": efoId, "size": size, "index": index}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenTargets_get_associated_phenotypes_by_disease_efoId",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenTargets_get_associated_phenotypes_by_disease_efoId"]
