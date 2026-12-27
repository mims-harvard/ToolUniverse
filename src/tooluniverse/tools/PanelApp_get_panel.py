"""
PanelApp_get_panel

Get the genes and details of one Genomics England PanelApp panel by panel ID: confidence level (3...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PanelApp_get_panel(
    panel_id: int,
    confidence_level: Optional[int | str] = None,
    gene_symbol: Optional[str] = None,
    limit: Optional[int] = 200,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the genes and details of one Genomics England PanelApp panel by panel ID: confidence level (3...

    Parameters
    ----------
    panel_id : int
        PanelApp panel ID (e.g., 504 for 'Inherited polyposis and early onset colorec...
    confidence_level : int | str
        Keep only entries of this confidence (optional): 3 green (diagnostic grade), ...
    gene_symbol : str
        Keep only this gene (optional), e.g. 'SCN1A'.
    limit : int
        Maximum number of genes to return (default 200; about 1 KB each).
    offset : int
        Zero-based position in the gene list; pass metadata.next_offset for the next ...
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
            "panel_id": panel_id,
            "confidence_level": confidence_level,
            "gene_symbol": gene_symbol,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PanelApp_get_panel",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PanelApp_get_panel"]
