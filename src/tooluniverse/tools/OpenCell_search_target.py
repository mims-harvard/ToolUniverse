"""
OpenCell_search_target

Fuzzy-search OpenCell (CZ Biohub proteome localization/interaction map of CRISPR-tagged HEK293T c...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenCell_search_target(
    gene_name: str,
    operation: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Fuzzy-search OpenCell (CZ Biohub proteome localization/interaction map of CRISPR-tagged HEK293T c...

    Parameters
    ----------
    operation : str
        Operation (fixed: search_target).
    gene_name : str
        HGNC gene symbol to search, e.g. 'STX7' or 'TP53'. Fuzzy; may return related ...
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
        for k, v in {"operation": operation, "gene_name": gene_name}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenCell_search_target",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenCell_search_target"]
