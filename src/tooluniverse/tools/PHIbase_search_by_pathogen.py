"""
PHIbase_search_by_pathogen

Search PHI-base (Pathogen-Host Interactions database) for experimentally validated virulence / pa...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PHIbase_search_by_pathogen(
    pathogen_species: str,
    mutant_phenotype: Optional[str] = None,
    limit: Optional[int] = 200,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search PHI-base (Pathogen-Host Interactions database) for experimentally validated virulence / pa...

    Parameters
    ----------
    pathogen_species : str
        Pathogen species name, case-insensitive substring (e.g. 'Salmonella enterica'...
    mutant_phenotype : str
        Optional mutant-phenotype filter, case-insensitive substring (e.g. 'reduced v...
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
            "pathogen_species": pathogen_species,
            "mutant_phenotype": mutant_phenotype,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PHIbase_search_by_pathogen",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PHIbase_search_by_pathogen"]
