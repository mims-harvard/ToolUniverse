"""
EBRAINS_atlas_list_parcellations

List brain parcellation maps in the EBRAINS multilevel atlas (siibra-api). Returns an object with...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def EBRAINS_atlas_list_parcellations(
    size: Optional[int] = None,
    page: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List brain parcellation maps in the EBRAINS multilevel atlas (siibra-api). Returns an object with...

    Parameters
    ----------
    size : int
        Page size (max items per page; default server value if omitted).
    page : int
        1-based page number for pagination.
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
    _args = {k: v for k, v in {"size": size, "page": page}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "EBRAINS_atlas_list_parcellations",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["EBRAINS_atlas_list_parcellations"]
