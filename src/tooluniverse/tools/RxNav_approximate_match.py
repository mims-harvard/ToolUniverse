"""
RxNav_approximate_match

Fuzzy-match a free-text drug term to RxNorm concepts using the NLM RxNav approximateTerm API. Han...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def RxNav_approximate_match(
    term: str,
    max_entries: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Fuzzy-match a free-text drug term to RxNorm concepts using the NLM RxNav approximateTerm API. Han...

    Parameters
    ----------
    term : str
        Free-text drug term to match, including possible misspellings or partial name...
    max_entries : int
        Optional maximum number of candidate concepts to return (positive integer). O...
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
        for k, v in {"term": term, "max_entries": max_entries}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "RxNav_approximate_match",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["RxNav_approximate_match"]
