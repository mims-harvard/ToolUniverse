"""
ModelArchive_get_model_file

Download the full mmCIF coordinate file for a ModelArchive computed structure model by accession ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ModelArchive_get_model_file(
    accession: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Download the full mmCIF coordinate file for a ModelArchive computed structure model by accession ...

    Parameters
    ----------
    accession : str
        ModelArchive accession, e.g. 'ma-bak-cepc-0001'.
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
    _args = {k: v for k, v in {"accession": accession}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "ModelArchive_get_model_file",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ModelArchive_get_model_file"]
