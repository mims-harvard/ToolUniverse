"""
gwas_get_variants_for_trait

Search the GWAS Catalog for all genetic variants (SNPs) linked to a specific disease or trait. Ac...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def gwas_get_variants_for_trait(
    disease_trait: Optional[str] = None,
    trait: Optional[str] = None,
    efo_uri: Optional[str] = None,
    efo_id: Optional[str] = None,
    efo_trait: Optional[str] = None,
    size: Optional[int] = None,
    limit: Optional[int] = None,
    page: Optional[int] = None,
    sort: Optional[str] = None,
    direction: Optional[str] = None,
    show_child_trait: Optional[bool] = True,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search the GWAS Catalog for all genetic variants (SNPs) linked to a specific disease or trait. Ac...

    Parameters
    ----------
    disease_trait : str
        Disease or trait name for text-based search (e.g., 'diabetes', 'breast cancer')
    trait : str
        Alias for disease_trait. Disease or trait name (e.g., 'type 2 diabetes', 'bre...
    efo_uri : str
        Full EFO ontology URI (e.g., 'http://purl.obolibrary.org/obo/MONDO_0005010')
    efo_id : str
        EFO/OBA term ID (e.g., 'MONDO_0005010', 'OBA_2050062'). Recommended for relia...
    efo_trait : str
        Exact EFO trait label. Use when you know the canonical trait string.
    size : int
        Number of results to return per page
    limit : int
        Alias for size. Number of results to return per page
    page : int
        Page number for pagination
    sort : str
        Sort field (e.g., 'p_value', 'or_value'). Defaults to 'p_value' so the most s...
    direction : str
        Sort direction ('asc' or 'desc'). Defaults to 'asc'.
    show_child_trait : bool
        Include results tagged with a more specific term (default true, as on the GWA...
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
            "disease_trait": disease_trait,
            "trait": trait,
            "efo_uri": efo_uri,
            "efo_id": efo_id,
            "efo_trait": efo_trait,
            "size": size,
            "limit": limit,
            "page": page,
            "sort": sort,
            "direction": direction,
            "show_child_trait": show_child_trait,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "gwas_get_variants_for_trait",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["gwas_get_variants_for_trait"]
