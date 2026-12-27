"""
EPA_SRS_get_substance_by_cas

Look up substances in the US EPA Substance Registry Services (SRS) by CAS Registry Number. Return...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def EPA_SRS_get_substance_by_cas(
    cas: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Look up substances in the US EPA Substance Registry Services (SRS) by CAS Registry Number. Return...

    Parameters
    ----------
    cas : str
        CAS Registry Number, e.g. '50-00-0'.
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
    _args = {k: v for k, v in {"cas": cas}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "EPA_SRS_get_substance_by_cas",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["EPA_SRS_get_substance_by_cas"]
