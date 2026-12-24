"""
WHOEurope_get_measure_data

Get the values of one WHO/Europe Data Warehouse measure by country, year and sex, e.g. registered...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def WHOEurope_get_measure_data(
    measure_code: str,
    countries: Optional[str | list[str]] = None,
    years: Optional[str | int | list[Any]] = None,
    sex: Optional[str] = None,
    include_group_averages: Optional[bool] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Get the values of one WHO/Europe Data Warehouse measure by country, year and sex, e.g. registered...

    Parameters
    ----------
    measure_code : str
        Measure code, e.g. 'HFAMDB_98' (deaths from all causes) or 'HFA_43' (life exp...
    countries : str | list[str]
        ISO3 codes ('KAZ'), country names ('Kazakhstan') or group codes ('CARINFONET'...
    years : str | int | list[Any]
        A year (2023), a range ('2015-2023') or a list of both ([1990, '2000-2005'])....
    sex : str
        'MALE', 'FEMALE' or 'ALL' (both sexes together). Omit to get a row for each s...
    include_group_averages : bool
        Also return WHO/Europe's averages for country groups, as rows with country nu...
    limit : int
        Rows to return (default 100, at most 1000). One row is one country, year and ...
    offset : int
        Rows to skip, for paging (metadata.next_offset).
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
        for k, v in {
            "measure_code": measure_code,
            "countries": countries,
            "years": years,
            "sex": sex,
            "include_group_averages": include_group_averages,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "WHOEurope_get_measure_data",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["WHOEurope_get_measure_data"]
