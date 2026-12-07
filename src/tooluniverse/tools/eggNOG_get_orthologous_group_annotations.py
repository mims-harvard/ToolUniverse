"""
eggNOG_get_orthologous_group_annotations

Get the functional annotation of an eggNOG 5.0 orthologous group (OG) by its identifier: the Gene...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def eggNOG_get_orthologous_group_annotations(
    og_id: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the functional annotation of an eggNOG 5.0 orthologous group (OG) by its identifier: the Gene...

    Parameters
    ----------
    og_id : str
        eggNOG orthologous group identifier, e.g. 'COG0001', 'KOG0001', 'arCOG00001',...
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
    _args = {k: v for k, v in {"og_id": og_id}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "eggNOG_get_orthologous_group_annotations",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["eggNOG_get_orthologous_group_annotations"]
