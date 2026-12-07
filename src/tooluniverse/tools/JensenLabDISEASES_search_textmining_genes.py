"""
JensenLabDISEASES_search_textmining_genes

JensenLab DISEASES text-mining search: human genes most co-mentioned with a free-text PubMed quer...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def JensenLabDISEASES_search_textmining_genes(
    query: str,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    JensenLab DISEASES text-mining search: human genes most co-mentioned with a free-text PubMed quer...

    Parameters
    ----------
    query : str
        PubMed-style text query, e.g. 'jetlag[tiab] OR jet-lag[tiab]'.
    limit : int
        Max genes to return (1-1000, default 10).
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
    _args = {k: v for k, v in {"query": query, "limit": limit}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "JensenLabDISEASES_search_textmining_genes",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["JensenLabDISEASES_search_textmining_genes"]
