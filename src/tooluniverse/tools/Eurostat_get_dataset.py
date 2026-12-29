"""
Eurostat_get_dataset

Retrieve statistical data from Eurostat (EU statistical office) for a specific dataset and filter...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Eurostat_get_dataset(
    datasetCode: str,
    geo: Optional[str] = None,
    unit: Optional[str] = None,
    na_item: Optional[str] = None,
    time: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve statistical data from Eurostat (EU statistical office) for a specific dataset and filter...

    Parameters
    ----------
    datasetCode : str
        Eurostat dataset code. Examples: 'demo_pjan' (population by age/sex), 'nama_1...
    geo : str
        Eurostat geo code(s), comma-separated for several. Countries are two-letter E...
    unit : str
        Unit of measurement filter, dataset-specific; comma-separated for several. Ex...
    na_item : str
        National accounts item filter for economic datasets, comma-separated for seve...
    time : str
        Time filter: one period ('2022'), a range ('2015:2022', sent as Eurostat's si...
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
            "datasetCode": datasetCode,
            "geo": geo,
            "unit": unit,
            "na_item": na_item,
            "time": time,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Eurostat_get_dataset",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Eurostat_get_dataset"]
