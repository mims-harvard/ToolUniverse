"""What openFDA's "No matches found!" means when a page was asked for.

openFDA answers a page past the last record exactly as it answers a search
without matches: HTTP 404 with the code NOT_FOUND. Read as "no match", a page
too far turns 1,195 labels into none, gives spelling advice for a correct name,
and lets a tool with a wider second search page through that search instead.
Only the first page of the same search tells the two apart.
"""

from typing import Any, Callable, Dict, Optional

import requests

# openFDA refuses a larger `skip` with HTTP 400.
MAX_SKIP = 25000

PAGING_LIMIT_NOTE = (
    f"openFDA serves no offset above {MAX_SKIP}. Narrow the search to reach the "
    "remaining records."
)


def is_no_match(body: Any) -> bool:
    """Whether a decoded answer is openFDA's "No matches found!"."""
    error = body.get("error") if isinstance(body, dict) else None
    return isinstance(error, dict) and error.get("code") == "NOT_FOUND"


def read_answer(response: requests.Response) -> Dict[str, Any]:
    """The decoded answer, "No matches found!" included; raises on a failure.

    A 404 without the code NOT_FOUND is a closed endpoint, not an empty result.
    """
    if response.status_code == 404:
        try:
            body = response.json()
        except ValueError:
            body = None
        if is_no_match(body):
            return body
    response.raise_for_status()
    return response.json()


def matching_total(body: Dict[str, Any]) -> int:
    """How many records match in all, from an answer with records."""
    total = ((body.get("meta") or {}).get("results") or {}).get("total")
    if isinstance(total, bool) or not isinstance(total, int):
        raise requests.exceptions.RequestException(
            "openFDA did not report how many records match"
        )
    return total


def total_if_past_end(
    skip: Optional[int], first_page: Callable[[], Dict[str, Any]]
) -> Optional[int]:
    """How many records match, when a "No matches found!" only meant "too far".

    ``first_page`` asks the same search from its first record and returns the
    decoded answer; what it raises on a failure is passed on. None means that
    the search has no match at all.
    """
    if not skip:
        return None
    body = first_page()
    return None if is_no_match(body) else matching_total(body)


def past_end_note(name: str, skip: int, total: int, what: str) -> str:
    """``name`` is the caller's paging argument, ``what`` the kind of record."""
    return (
        f"{name}={skip} is past the last of the {total} matching {what}. "
        f"Use a smaller {name}."
    )
