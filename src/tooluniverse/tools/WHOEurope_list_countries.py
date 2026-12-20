"""
WHOEurope_list_countries

List the countries (with ISO3 codes) and the country groups of the WHO/Europe Data Warehouse, or ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def WHOEurope_list_countries(
    group: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List the countries (with ISO3 codes) and the country groups of the WHO/Europe Data Warehouse, or ...

    Parameters
    ----------
    group : str
        Group code or name whose member countries are wanted, e.g. 'CARINFONET'. Omit...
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
    _args = {k: v for k, v in {"group": group}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "WHOEurope_list_countries",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["WHOEurope_list_countries"]
