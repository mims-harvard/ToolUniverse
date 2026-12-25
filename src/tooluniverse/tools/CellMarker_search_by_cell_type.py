"""
CellMarker_search_by_cell_type

Search the CellMarker 3.0 database for marker genes of a cell-type phrase. Matching respects phra...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CellMarker_search_by_cell_type(
    cell_name: str,
    species: Optional[str | int] = None,
    tissue_type: Optional[str] = None,
    limit: Optional[int] = 200,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search the CellMarker 3.0 database for marker genes of a cell-type phrase. Matching respects phra...

    Parameters
    ----------
    cell_name : str
        Cell type name to search for (e.g., 'T cell', 'Macrophage', 'B cell', 'Fibrob...
    species : str | int
        Species filter. If omitted, searches both species. Common name ('human'), sci...
    tissue_type : str
        Filter results by tissue type (e.g., 'Blood', 'Lung', 'Brain'). Case-insensit...
    limit : int
        Maximum records to return. Default 200; total_records reports how many matche...
    offset : int
        Records to skip before returning, for paging through total_records. Use data....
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
            "cell_name": cell_name,
            "species": species,
            "tissue_type": tissue_type,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CellMarker_search_by_cell_type",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CellMarker_search_by_cell_type"]
