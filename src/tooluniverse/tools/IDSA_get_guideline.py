"""
IDSA_get_guideline

Read an IDSA (Infectious Diseases Society of America) guideline by PMID (from IDSA_search_guideli...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def IDSA_get_guideline(
    pmid: Optional[str] = None,
    url: Optional[str] = None,
    query: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Read an IDSA (Infectious Diseases Society of America) guideline by PMID (from IDSA_search_guideli...

    Parameters
    ----------
    pmid : str
        PubMed ID (PMID) from IDSA_search_guidelines.
    url : str
        Instead of pmid: a page https://www.idsociety.org/practice-guideline/... Its ...
    query : str
        Optional words to look for in the full text (e.g., 'cefiderocol CRAB'): retur...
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
        for k, v in {"pmid": pmid, "url": url, "query": query}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "IDSA_get_guideline",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["IDSA_get_guideline"]
