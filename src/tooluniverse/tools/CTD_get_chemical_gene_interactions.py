"""
CTD_get_chemical_gene_interactions

Get CTD's curated chemical-gene interactions for a chemical: which genes it affects, how (express...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CTD_get_chemical_gene_interactions(
    input_terms: str,
    organism: Optional[str] = None,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Get CTD's curated chemical-gene interactions for a chemical: which genes it affects, how (express...

    Parameters
    ----------
    input_terms : str
        Chemical name, CAS Registry Number, or MeSH/CTD chemical ID (e.g. 'cisplatin'...
    organism : str
        Keep only interactions curated in this species, by name or NCBI taxonomy ID (...
    limit : int
        Maximum associations per page.
    offset : int
        Zero-based association offset; continue with metadata.next_offset while metad...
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
            "input_terms": input_terms,
            "organism": organism,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CTD_get_chemical_gene_interactions",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CTD_get_chemical_gene_interactions"]
