"""
OpenCell_get_interactors

Return the IP-MS (immunoprecipitation mass-spec) interaction partners for an OpenCell target, wit...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenCell_get_interactors(
    operation: Optional[str] = None,
    cell_line_id: Optional[int] = None,
    pulldown_id: Optional[int] = None,
    include_nonsignificant: Optional[bool] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Return the IP-MS (immunoprecipitation mass-spec) interaction partners for an OpenCell target, wit...

    Parameters
    ----------
    operation : str
        Operation (fixed: get_interactors).
    cell_line_id : int
        OpenCell cell line id; its best pulldown is resolved automatically. Alternati...
    pulldown_id : int
        OpenCell pulldown id (from a cell line's best_pulldown.id). Alternative to ce...
    include_nonsignificant : bool
        If true, also return the full list of non-significant hits (can be thousands)...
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
            "cell_line_id": cell_line_id,
            "pulldown_id": pulldown_id,
            "include_nonsignificant": include_nonsignificant,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenCell_get_interactors",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenCell_get_interactors"]
