"""
KDIGO_search_guideline

Search KDIGO (Kidney Disease: Improving Global Outcomes) international nephrology clinical practi...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def KDIGO_search_guideline(
    query: str,
    topic: Optional[str] = None,
    max_passages: Optional[int] = 6,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> Any:
    """
    Search KDIGO (Kidney Disease: Improving Global Outcomes) international nephrology clinical practi...

    Parameters
    ----------
    topic : str
        KDIGO guideline topic (e.g., 'ckd', 'aki', 'diabetes in ckd', 'blood pressure...
    query : str
        Clinical drug or management keywords to match within the guideline (e.g., 'me...
    max_passages : int
        Maximum number of matching Recommendation / Practice Point passages to return...
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    Any
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {
            "topic": topic,
            "query": query,
            "max_passages": max_passages,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "KDIGO_search_guideline",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["KDIGO_search_guideline"]
