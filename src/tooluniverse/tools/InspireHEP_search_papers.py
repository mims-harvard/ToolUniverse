"""
InspireHEP_search_papers

Search high-energy physics literature in INSPIRE-HEP. Results use exact one-based page pagination...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def InspireHEP_search_papers(
    q: str,
    sort: Optional[str] = None,
    size: Optional[int] = 10,
    page: Optional[int] = 1,
    fields: Optional[
        str
    ] = "titles,first_author,author_count,collaborations,arxiv_eprints,publication_info,citation_count,abstracts,dois,document_type,earliest_date,texkeys,number_of_pages",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search high-energy physics literature in INSPIRE-HEP. Results use exact one-based page pagination...

    Parameters
    ----------
    q : str
        INSPIRE search query. Examples: 'higgs boson discovery', 'author:einstein', '...
    sort : str
        Sort order. Values: 'mostrecent' (default), 'mostcited'. Examples: 'mostcited...
    size : int
        Results per page (1-25, default 10)
    page : int
        One-based result page. Continue with metadata.next_page.
    fields : str
        Comma-separated INSPIRE metadata fields to return. The default leaves out `au...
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
            "q": q,
            "sort": sort,
            "size": size,
            "page": page,
            "fields": fields,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "InspireHEP_search_papers",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["InspireHEP_search_papers"]
