"""
OpenNeuro_get_snapshot_files

List the files of a specific version (snapshot) of an OpenNeuro dataset, in every folder below th...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenNeuro_get_snapshot_files(
    datasetId: str,
    tag: str,
    folder: Optional[str] = None,
    path_contains: Optional[str] = None,
    limit: Optional[int] = 200,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List the files of a specific version (snapshot) of an OpenNeuro dataset, in every folder below th...

    Parameters
    ----------
    datasetId : str
        OpenNeuro dataset ID (e.g., 'ds000001')
    tag : str
        Snapshot tag / version, as returned by OpenNeuro_get_dataset_snapshots (e.g.,...
    folder : str
        List only this folder and everything below it, e.g. 'sub-01' or 'sub-01/func'...
    path_contains : str
        Keep only files whose path contains this text (case-insensitive), e.g. 'sub-0...
    limit : int
        Files to return (default 200).
    offset : int
        Zero-based position to continue from (metadata.next_offset).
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
            "datasetId": datasetId,
            "tag": tag,
            "folder": folder,
            "path_contains": path_contains,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenNeuro_get_snapshot_files",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenNeuro_get_snapshot_files"]
