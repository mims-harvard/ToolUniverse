"""
FDA_search_label_text

Provides information on a drug's safety, risks and warnings, drug interactions, metabolism and ph...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def FDA_search_label_text(
    drug_name: str,
    query: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Provides information on a drug's safety, risks and warnings, drug interactions, metabolism and ph...

    Parameters
    ----------
    drug_name : str
        The drug's generic or brand name, e.g. 'tramadol' or 'Ultram'.
    query : str
        The topic to find in the label, in a few words, e.g. 'renal impairment dose',...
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
        for k, v in {"drug_name": drug_name, "query": query}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "FDA_search_label_text",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["FDA_search_label_text"]
