"""
DepMap_get_cell_lines

Get a page of cancer cell line and organoid models from DepMap/Sanger with their metadata, option...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def DepMap_get_cell_lines(
    tissue: Optional[str] = None,
    cancer_type: Optional[str] = None,
    page_size: Optional[int] = 20,
    page: Optional[int] = 1,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get a page of cancer cell line and organoid models from DepMap/Sanger with their metadata, option...

    Parameters
    ----------
    tissue : str
        Filter by tissue name, exactly as the registry spells it and case-sensitively...
    cancer_type : str
        Filter by cancer type name, exactly as the registry spells it and case-sensit...
    page_size : int
        Number of results (1-100)
    page : int
        One-based result page (default 1). Continue with metadata.next_page while met...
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
            "tissue": tissue,
            "cancer_type": cancer_type,
            "page_size": page_size,
            "page": page,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "DepMap_get_cell_lines",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["DepMap_get_cell_lines"]
