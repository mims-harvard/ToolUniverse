"""
T3DB_search_toxins

Search for toxins by name or keyword in the T3DB (Toxin and Toxin-Target Database). Returns match...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def T3DB_search_toxins(
    query: str,
    page: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search for toxins by name or keyword in the T3DB (Toxin and Toxin-Target Database). Returns match...

    Parameters
    ----------
    query : str
        Toxin name or keyword (e.g., 'arsenic', 'lead', 'mercury', 'bisphenol')
    page : int
        Result page, starting at 1 (default). Continue with metadata.next_page.
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    list[Any] | dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {k: v for k, v in {"query": query, "page": page}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "T3DB_search_toxins",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["T3DB_search_toxins"]
