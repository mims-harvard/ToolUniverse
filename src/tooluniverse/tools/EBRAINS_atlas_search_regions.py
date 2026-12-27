"""
EBRAINS_atlas_search_regions

Search brain regions within one EBRAINS parcellation map (siibra-api). Give parcellation_id (an @...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def EBRAINS_atlas_search_regions(
    parcellation_id: str,
    find: Optional[str] = None,
    size: Optional[int] = None,
    page: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search brain regions within one EBRAINS parcellation map (siibra-api). Give parcellation_id (an @...

    Parameters
    ----------
    parcellation_id : str
        Parcellation @id, e.g. 'minds/core/parcellationatlas/v1.0.0/94c1125b-b87e-45e...
    find : str
        Region-name substring filter, e.g. 'hippocampus'. Omit to list all regions.
    size : int
        Page size.
    page : int
        1-based page number.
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
            "parcellation_id": parcellation_id,
            "find": find,
            "size": size,
            "page": page,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "EBRAINS_atlas_search_regions",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["EBRAINS_atlas_search_regions"]
