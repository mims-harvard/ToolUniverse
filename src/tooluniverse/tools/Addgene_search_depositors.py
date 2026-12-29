"""
Addgene_search_depositors

Search for Addgene depositors (PIs / principal investigators) by name. The Developers API has no ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Addgene_search_depositors(
    name: str,
    operation: Optional[str] = "search_depositors",
    institution: Optional[str] = None,
    limit: Optional[int] = 50,
    page: Optional[int] = 1,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search for Addgene depositors (PIs / principal investigators) by name. The Developers API has no ...

    Parameters
    ----------
    operation : str
        Operation type
    name : str
        PI or depositor name to search (e.g., 'Feng Zhang', 'Jennifer Doudna')
    institution : str
        Unsupported by the Addgene Developers API. Supplying this field returns an ex...
    limit : int
        Number of matching plasmids to scan for depositor information on this page.
    page : int
        One-based plasmid result page. Use metadata.next_page to continue scanning de...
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
        for k, v in {
            "operation": operation,
            "name": name,
            "institution": institution,
            "limit": limit,
            "page": page,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Addgene_search_depositors",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Addgene_search_depositors"]
