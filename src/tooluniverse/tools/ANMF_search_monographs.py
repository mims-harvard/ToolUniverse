"""
ANMF_search_monographs

Search the Australasian Neonatal Medicines Formulary (ANMF), a consensus clinical formulary of ab...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ANMF_search_monographs(
    query: Optional[str] = None,
    limit: Optional[int] = 10,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search the Australasian Neonatal Medicines Formulary (ANMF), a consensus clinical formulary of ab...

    Parameters
    ----------
    query : str
        Medication name, or part of one, to search in ANMF neonatal monographs (e.g.,...
    limit : int
        Maximum number of matching editions to return (default: 10, max: 400, enough ...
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
            "name": "ANMF_search_monographs",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ANMF_search_monographs"]
