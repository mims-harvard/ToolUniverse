"""
EBRAINS_atlas_get_region

Get the detailed record for one brain region in an EBRAINS parcellation (siibra-api). Give region...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def EBRAINS_atlas_get_region(
    region_id: str,
    parcellation_id: str,
    space_id: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the detailed record for one brain region in an EBRAINS parcellation (siibra-api). Give region...

    Parameters
    ----------
    region_id : str
        Region name or @id, e.g. 'CA1 (Hippocampus)'.
    parcellation_id : str
        Parcellation @id the region belongs to.
    space_id : str
        Optional reference-space @id to resolve the region's location in that space, ...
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
            "region_id": region_id,
            "parcellation_id": parcellation_id,
            "space_id": space_id,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "EBRAINS_atlas_get_region",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["EBRAINS_atlas_get_region"]
