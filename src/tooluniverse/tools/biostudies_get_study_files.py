"""
biostudies_get_study_files

List the files of a BioStudies study from the archive's own file manifest (/files/{accession}), w...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def biostudies_get_study_files(
    accession: str,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    List the files of a BioStudies study from the archive's own file manifest (/files/{accession}), w...

    Parameters
    ----------
    accession : str
        BioStudies accession number, e.g. 'S-BIAD144', 'S-BSST429', 'E-GEOD-26319'.
    limit : int
        Files per page (default 100, max 500).
    offset : int
        Zero-based file offset. Continue with metadata.next_offset.
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    list[Any] | dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {"accession": accession, "limit": limit, "offset": offset}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "biostudies_get_study_files",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["biostudies_get_study_files"]
