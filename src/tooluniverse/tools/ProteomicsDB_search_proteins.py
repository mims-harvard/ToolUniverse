"""
ProteomicsDB_search_proteins

Search ProteomicsDB proteins by gene symbol, UniProt accession, or protein name with OData offset...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ProteomicsDB_search_proteins(
    query: str,
    operation: Optional[str] = "search_proteins",
    organism_id: Optional[int | str] = None,
    max_results: Optional[int] = 20,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search ProteomicsDB proteins by gene symbol, UniProt accession, or protein name with OData offset...

    Parameters
    ----------
    operation : str
        Operation type
    query : str
        Search term - gene symbol (e.g., 'KRAS', 'TP53'), UniProt ID (e.g., 'P04637')...
    organism_id : int | str
        NCBI taxonomy ID for organism filter. Default: 9606 (human). Other options: 1...
    max_results : int
        Maximum raw OData rows to request (default: 20, max: 100)
    offset : int
        Number of raw matching rows to skip. Continue with metadata.next_offset.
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
            "query": query,
            "organism_id": organism_id,
            "max_results": max_results,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ProteomicsDB_search_proteins",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ProteomicsDB_search_proteins"]
