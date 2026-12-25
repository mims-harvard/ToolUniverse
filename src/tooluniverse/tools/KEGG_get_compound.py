"""
KEGG_get_compound

Get complete KEGG compound/metabolite details. In addition to names, formula, mass, pathways, enz...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def KEGG_get_compound(
    compound_id: str,
    include_raw: Optional[bool] = False,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get complete KEGG compound/metabolite details. In addition to names, formula, mass, pathways, enz...

    Parameters
    ----------
    compound_id : str
        KEGG compound ID (e.g., 'C00002' for ATP, 'C00031' for D-Glucose, 'C00033' fo...
    include_raw : bool
        Also give the record as KEGG's original text (raw_data), and every line of ra...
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
        for k, v in {"compound_id": compound_id, "include_raw": include_raw}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "KEGG_get_compound",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["KEGG_get_compound"]
