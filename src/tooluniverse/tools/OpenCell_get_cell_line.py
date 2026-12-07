"""
OpenCell_get_cell_line

Fetch the full OpenCell record for one endogenously tagged cell line by numeric cell_line_id: liv...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenCell_get_cell_line(
    cell_line_id: int,
    operation: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Fetch the full OpenCell record for one endogenously tagged cell line by numeric cell_line_id: liv...

    Parameters
    ----------
    operation : str
        Operation (fixed: get_cell_line).
    cell_line_id : int
        OpenCell numeric cell line id (e.g. 765). Obtain via OpenCell_search_target (...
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
        for k, v in {"operation": operation, "cell_line_id": cell_line_id}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenCell_get_cell_line",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenCell_get_cell_line"]
