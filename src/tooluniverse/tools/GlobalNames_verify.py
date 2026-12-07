"""
GlobalNames_verify

Reconcile one or more scientific (Latin) names against the Global Names Verifier, which indexes m...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def GlobalNames_verify(
    names: str,
    data_sources: Optional[str] = None,
    all_matches: Optional[bool] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Reconcile one or more scientific (Latin) names against the Global Names Verifier, which indexes m...

    Parameters
    ----------
    names : str
        One scientific name, or several separated by a vertical bar '|'. Examples: 'P...
    data_sources : str
        Optional comma-separated list of numeric data source IDs to restrict the best...
    all_matches : bool
        Optional. When true, also return up to 50 alternative matches per name across...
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
    _args = {
        k: v
        for k, v in {
            "names": names,
            "data_sources": data_sources,
            "all_matches": all_matches,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "GlobalNames_verify",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["GlobalNames_verify"]
