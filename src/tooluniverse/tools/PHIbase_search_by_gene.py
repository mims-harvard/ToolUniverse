"""
PHIbase_search_by_gene

Search PHI-base (Pathogen-Host Interactions database) for curated records of a pathogen gene by g...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PHIbase_search_by_gene(
    gene_name: str,
    pathogen_species: Optional[str] = None,
    limit: Optional[int] = 200,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search PHI-base (Pathogen-Host Interactions database) for curated records of a pathogen gene by g...

    Parameters
    ----------
    gene_name : str
        Pathogen gene name, exact case-insensitive match (e.g. 'hilA', 'ssrB', 'toxA').
    pathogen_species : str
        Optional pathogen species filter, case-insensitive substring (e.g. 'Salmonell...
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
            "gene_name": gene_name,
            "pathogen_species": pathogen_species,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PHIbase_search_by_gene",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PHIbase_search_by_gene"]
