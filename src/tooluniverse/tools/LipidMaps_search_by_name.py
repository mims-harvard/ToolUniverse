"""
LipidMaps_search_by_name

Search LIPID MAPS by lipidomics abbreviation, or by lipid name when the text is no abbreviation (...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def LipidMaps_search_by_name(
    input_value: str,
    output_item: Optional[str] = "all",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any] | list[Any]:
    """
    Search LIPID MAPS by lipidomics abbreviation, or by lipid name when the text is no abbreviation (...

    Parameters
    ----------
    input_value : str
        Lipid abbreviation used in lipidomics (e.g., 'DHA', 'EPA', 'PC 34:1', 'PC 16:...
    output_item : str
        Type of output. Options: 'all', 'name', 'formula', 'exactmass', 'smiles', 'cl...
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    dict[str, Any] | list[Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {"input_value": input_value, "output_item": output_item}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "LipidMaps_search_by_name",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["LipidMaps_search_by_name"]
