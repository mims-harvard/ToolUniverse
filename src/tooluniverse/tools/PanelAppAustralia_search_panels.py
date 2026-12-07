"""
PanelAppAustralia_search_panels

Search PanelApp Australia (panelapp-aus.org), the Australian Genomics instance of PanelApp, for c...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PanelAppAustralia_search_panels(
    search: str,
    operation: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search PanelApp Australia (panelapp-aus.org), the Australian Genomics instance of PanelApp, for c...

    Parameters
    ----------
    operation : str
        Operation (fixed; injected by the framework).
    search : str
        Substring to match against panel name/disease group/relevant disorders, e.g. ...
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
        for k, v in {"operation": operation, "search": search}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PanelAppAustralia_search_panels",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PanelAppAustralia_search_panels"]
