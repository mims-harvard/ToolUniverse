"""
LncBook_search_entities

Search the LncBook 2.0 human lncRNA knowledgebase (NGDC/CNCB) for entities matching a term. Retur...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def LncBook_search_entities(
    query: str,
    operation: Optional[str] = "search_entities",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search the LncBook 2.0 human lncRNA knowledgebase (NGDC/CNCB) for entities matching a term. Retur...

    Parameters
    ----------
    operation : str
        Operation (fixed)
    query : str
        Required: search term, e.g. a gene symbol ('HOTAIR'), disease name ('breast')...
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
        for k, v in {"operation": operation, "query": query}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "LncBook_search_entities",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["LncBook_search_entities"]
