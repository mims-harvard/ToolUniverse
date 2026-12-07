"""
PanelAppAustralia_get_panel

Get the full gene list and details for a specific PanelApp Australia (panelapp-aus.org) gene pane...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PanelAppAustralia_get_panel(
    panel_id: int,
    operation: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the full gene list and details for a specific PanelApp Australia (panelapp-aus.org) gene pane...

    Parameters
    ----------
    operation : str
        Operation (fixed; injected by the framework).
    panel_id : int
        PanelApp Australia panel ID (e.g. 3149 for 'Achromatopsia'). Find IDs with Pa...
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
        for k, v in {"operation": operation, "panel_id": panel_id}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PanelAppAustralia_get_panel",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PanelAppAustralia_get_panel"]
