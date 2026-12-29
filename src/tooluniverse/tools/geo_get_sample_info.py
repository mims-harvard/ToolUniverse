"""
geo_get_sample_info

List the individual samples (GSM records) of a GEO Series (GSE), curated DataSet (GDS) or a singl...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def geo_get_sample_info(
    dataset_id: str,
    limit: Optional[int] = 50,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List the individual samples (GSM records) of a GEO Series (GSE), curated DataSet (GDS) or a singl...

    Parameters
    ----------
    dataset_id : str
        GEO Series, DataSet or Sample accession, e.g. 'GSE12345', 'GDS1234' or 'GSM30...
    limit : int
        Maximum number of samples to return (1-500, default 50).
    offset : int
        Number of samples to skip; advance by 'returned' while has_more is true.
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
        for k, v in {"dataset_id": dataset_id, "limit": limit, "offset": offset}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "geo_get_sample_info",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["geo_get_sample_info"]
