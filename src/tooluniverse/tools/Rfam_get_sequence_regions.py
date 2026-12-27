"""
Rfam_get_sequence_regions

Get the genomic regions that contain members of an RNA family: sequence accession, start, end, bi...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Rfam_get_sequence_regions(
    family_id: str,
    operation: Optional[str] = "get_sequence_regions",
    format: Optional[str] = "text",
    page: Optional[int] = None,
    page_size: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the genomic regions that contain members of an RNA family: sequence accession, start, end, bi...

    Parameters
    ----------
    operation : str
        Operation type
    family_id : str
        Required: Rfam accession or family name
    format : str
        Output format
    page : int
        Page number, from 1. When page or page_size is given, records are returned pa...
    page_size : int
        Regions per page (default 100, at most 200).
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
            "family_id": family_id,
            "format": format,
            "page": page,
            "page_size": page_size,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Rfam_get_sequence_regions",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Rfam_get_sequence_regions"]
