"""UMLS /search has no pagination any more, and the tools no longer claim it.

NLM's own documentation for /search says "Each search request returns a single
page of up to 200 results; pagination is no longer supported". Its parameter
table has no pageNumber row at all, and lists pageSize with valid value 200,
default 200, "Fixed value; pagination is not supported".
/content/current/CUI/{cui} returns one concept and documents apiKey alone.

These tools used to offer pageNumber on all five, send it, and echo it back in
metadata.query as though UMLS had turned a page; pageSize was capped at 25,
an eighth of the page the service serves by default. No UMLS key is available
here, so the request is recorded rather than sent and the reply is a recorded
one -- the parameter table above is the evidence for what the service takes.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import tooluniverse
from tooluniverse.umls_tool import UMLSRESTTool

_CONFIGS = json.loads(
    (
        Path(tooluniverse.__file__).resolve().parent / "data" / "umls_tools.json"
    ).read_text()
)
_BY_NAME = {tool["name"]: tool for tool in _CONFIGS}

# Recorded from NLM's documented /search sample shape: one page, the match
# total in result.recCount, and UMLS's own echo of pageNumber/pageSize.
SEARCH_REPLY = {
    "pageSize": 200,
    "pageNumber": 1,
    "result": {
        "classType": "searchResults",
        "results": [
            {
                "ui": "C0011849",
                "rootSource": "SNOMEDCT_US",
                "name": "Diabetes mellitus",
            },
            {"ui": "C0011860", "rootSource": "SNOMEDCT_US", "name": "Type 2 diabetes"},
        ],
        "recCount": 170,
    },
}

CONCEPT_REPLY = {
    "pageSize": 25,
    "pageNumber": 1,
    "pageCount": 1,
    "result": {
        "ui": "C0011849",
        "name": "Diabetes Mellitus",
        "atoms": "https://uts-ws.nlm.nih.gov/rest/content/2026AA/CUI/C0011849/atoms",
        "definitions": (
            "https://uts-ws.nlm.nih.gov/rest/content/2026AA/CUI/C0011849/definitions"
        ),
        "relations": (
            "https://uts-ws.nlm.nih.gov/rest/content/2026AA/CUI/C0011849/relations"
        ),
        "semanticTypes": [{"name": "Disease or Syndrome"}],
    },
}


def _tool(name, reply):
    tool = UMLSRESTTool(_BY_NAME[name])
    tool.credential = lambda key, fallback=None: "test-key"
    response = MagicMock(status_code=200)
    response.json.return_value = reply
    return tool, response


def test_search_never_sends_pagenumber_and_says_it_was_dropped():
    tool, response = _tool("umls_search_concepts", SEARCH_REPLY)
    with patch("tooluniverse.umls_tool.requests.get", return_value=response) as get:
        result = tool.run({"query": "diabetes", "pageNumber": 3})

    sent = get.call_args.kwargs["params"]
    assert "pageNumber" not in sent
    assert result["status"] == "success"
    # Never echo a parameter that was not applied.
    assert "pageNumber" not in result["metadata"]["query"]
    assert result["metadata"]["ignored_arguments"] == ["pageNumber"]
    assert "does not support it" in result["metadata"]["ignored_note"]
    assert "recCount" in result["metadata"]["pagination"]


def test_search_asks_for_the_page_size_requested_not_a_quarter_of_it():
    tool, response = _tool("umls_search_concepts", SEARCH_REPLY)
    with patch("tooluniverse.umls_tool.requests.get", return_value=response) as get:
        tool.run({"query": "diabetes", "pageSize": 200})

    # Capped at 25 before: a caller asking for the service's own page got an
    # eighth of it.
    assert get.call_args.kwargs["params"]["pageSize"] == 200


def test_concept_details_sends_no_paging_at_all():
    tool, response = _tool("umls_get_concept_details", CONCEPT_REPLY)
    with patch("tooluniverse.umls_tool.requests.get", return_value=response) as get:
        result = tool.run({"cui": "C0011849", "pageNumber": 2, "pageSize": 100})

    sent = get.call_args.kwargs["params"]
    assert "pageNumber" not in sent
    assert "pageSize" not in sent
    assert sorted(result["metadata"]["ignored_arguments"]) == ["pageNumber", "pageSize"]
    # A single-concept endpoint has no page to describe.
    assert "pagination" not in result["metadata"]


def test_the_sibling_search_tools_dropped_pagenumber_too():
    for name in ("icd_search_codes", "snomed_search_concepts", "loinc_search_codes"):
        tool, response = _tool(name, SEARCH_REPLY)
        with patch("tooluniverse.umls_tool.requests.get", return_value=response) as get:
            result = tool.run({"query": "diabetes", "pageNumber": 2})
        assert "pageNumber" not in get.call_args.kwargs["params"], name
        assert result["metadata"]["ignored_arguments"] == ["pageNumber"], name


def test_no_umls_tool_still_advertises_pagenumber():
    for tool in _CONFIGS:
        properties = tool["parameter"]["properties"]
        assert "pageNumber" not in properties, tool["name"]
        if not tool["fields"]["endpoint"].startswith("/search"):
            assert "pageSize" not in properties, tool["name"]
        for example in tool.get("test_examples") or []:
            assert "pageNumber" not in example, tool["name"]


def test_page_size_above_the_documented_maximum_is_clamped_not_silently_cut():
    tool, response = _tool("umls_search_concepts", SEARCH_REPLY)
    with patch("tooluniverse.umls_tool.requests.get", return_value=response) as get:
        tool.run({"query": "diabetes", "pageSize": 5000})
    assert get.call_args.kwargs["params"]["pageSize"] == 200


def test_a_page_size_that_is_not_a_number_is_refused_without_a_request():
    tool, response = _tool("umls_search_concepts", SEARCH_REPLY)
    with patch("tooluniverse.umls_tool.requests.get", return_value=response) as get:
        result = tool.run({"query": "diabetes", "pageSize": "lots"})
    get.assert_not_called()
    assert result["status"] == "error"
    assert "1 to 200" in result["error"]
