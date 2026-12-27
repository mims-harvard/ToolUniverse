"""
PMC_search_fulltext

Finds what published articles say on a clinical question: dosing and dosing intervals in a patien...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PMC_search_fulltext(
    query: str,
    max_articles: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Finds what published articles say on a clinical question: dosing and dosing intervals in a patien...

    Parameters
    ----------
    query : str
        A few words: the medicine (generic or brand name), the patient group or condi...
    max_articles : int
        How many articles to read in full (1-10; default 6, or 3 per medicine when th...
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
        for k, v in {"query": query, "max_articles": max_articles}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PMC_search_fulltext",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PMC_search_fulltext"]
