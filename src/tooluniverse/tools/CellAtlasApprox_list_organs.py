"""
CellAtlasApprox_list_organs

List the organs/tissues covered by an organism's reference atlas in Cell Atlas Approximations (at...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CellAtlasApprox_list_organs(
    organism: str | int,
    measurement_type: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List the organs/tissues covered by an organism's reference atlas in Cell Atlas Approximations (at...

    Parameters
    ----------
    organism : str | int
        Organism short code, e.g. 'h_sapiens' or 'm_musculus'. Also a common name ('h...
    measurement_type : str
        Measurement modality (default 'gene_expression').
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
        for k, v in {"organism": organism, "measurement_type": measurement_type}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CellAtlasApprox_list_organs",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CellAtlasApprox_list_organs"]
