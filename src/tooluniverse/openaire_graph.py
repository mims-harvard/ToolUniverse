"""Search OpenAIRE's Graph API for datasets and software.

``api.openaire.eu/search/datasets`` and ``/search/software`` answer every request with
HTTP 405 since OpenAIRE moved them here. The publication and project searches still work.
"""

from typing import Any

import requests

GRAPH_URL = "https://api.openaire.eu/graph/v2/researchProducts"
MAX_PAGE_SIZE = 100
# The API refuses to page past this many records.
MAX_RECORDS = 10_000

_ACCESS = {
    "OPEN": "Open Access",
    "CLOSED": "Closed Access",
    "RESTRICTED": "Restricted",
    "EMBARGO": "Embargo",
    "OPEN SOURCE": "Open Source",
}


def search(
    product_type: str,
    keywords: str,
    page: int,
    page_size: int,
    timeout: int,
    **filters: Any,
) -> tuple[int, list[dict[str, Any]]]:
    """Return (total matches, one page of records); raises like ``requests.get``."""
    params = {
        "search": keywords,
        "type": product_type,
        "page": page,
        "pageSize": page_size,
        **{name: value for name, value in filters.items() if value},
    }
    response = requests.get(GRAPH_URL, params=params, timeout=timeout)
    if response.status_code == 400:
        # The body says what is wrong with the search, e.g. unmatched parentheses.
        try:
            reason = response.json().get("message")
        except ValueError:
            reason = None
        if reason:
            raise requests.HTTPError(
                f"OpenAIRE refused the search: {reason}", response=response
            )
    response.raise_for_status()
    body = response.json()
    records = [_record(item) for item in body.get("results") or []]
    return int(body["header"]["numFound"]), records


def _record(item: dict[str, Any]) -> dict[str, Any]:
    # Some records carry their DOI on an instance only.
    pids = list(item.get("pids") or [])
    for instance in item.get("instances") or []:
        pids += instance.get("pids") or []
        pids += instance.get("alternateIdentifiers") or []
    doi = next((p.get("value") for p in pids if p.get("scheme") == "doi"), None)
    urls = [url for i in item.get("instances") or [] for url in i.get("urls") or []]
    access = (item.get("bestAccessRight") or {}).get("label")
    subjects = [
        (s.get("subject") or {}).get("value") for s in item.get("subjects") or []
    ]
    impact = (item.get("indicators") or {}).get("citationImpact") or {}
    citations = impact.get("citationCount")
    return {
        "title": item.get("mainTitle"),
        "description": next((d for d in item.get("descriptions") or [] if d), None),
        "creators": [
            a["fullName"] for a in item.get("authors") or [] if a.get("fullName")
        ],
        "date": item.get("publicationDate"),
        "publisher": item.get("publisher"),
        "access": _ACCESS.get(access, access),
        "doi": doi,
        "url": item.get("codeRepositoryUrl")
        or (urls[0] if urls else None)
        or (f"https://doi.org/{doi}" if doi else None),
        "subjects": list(dict.fromkeys(s for s in subjects if s)),
        "language": (item.get("language") or {}).get("label"),
        "citation_count": None if citations is None else int(citations),
    }
