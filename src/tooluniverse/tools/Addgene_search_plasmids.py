"""
Addgene_search_plasmids

Search Addgene's plasmid catalog by plasmid name, insert gene, free-text relevance keyword, speci...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Addgene_search_plasmids(
    operation: Optional[str] = "search_plasmids",
    query: Optional[str] = None,
    gene: Optional[str] = None,
    keyword: Optional[str] = None,
    organism: Optional[str] = None,
    vector_type: Optional[str] = None,
    limit: Optional[int] = 10,
    page: Optional[int] = 1,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search Addgene's plasmid catalog by plasmid name, insert gene, free-text relevance keyword, speci...

    Parameters
    ----------
    operation : str
        Operation type
    query : str
        Plasmid name to search, e.g. 'pSpCas9' or 'pX330'. Matches the name field onl...
    gene : str
        Insert gene symbol, e.g. 'TP53' or 'Cas9'. Maps to the catalog's 'genes' filt...
    keyword : str
        Free-text relevance search over the whole record, e.g. 'GFP' or 'lentiviral'....
    organism : str
        Filter by organism/species (e.g., 'Human', 'Mouse', 'E. coli'). Maps to the s...
    vector_type : str
        Filter by vector type (e.g., 'AAV', 'Lentiviral', 'Retroviral', 'Mammalian Ex...
    limit : int
        Maximum number of results to return (default 10, max 100)
    page : int
        One-based Addgene result page. Use metadata.next_page_number to continue.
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
            "gene": gene,
            "keyword": keyword,
            "organism": organism,
            "vector_type": vector_type,
            "limit": limit,
            "page": page,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Addgene_search_plasmids",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Addgene_search_plasmids"]
