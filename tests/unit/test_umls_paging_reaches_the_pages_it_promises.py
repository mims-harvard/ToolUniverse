"""UMLS paging: what the service does, not what its documentation says.

NLM's documentation for /search says "Each search request returns a single page
of up to 200 results; pagination is no longer supported", and its parameter
table has no pageNumber row. The live service still paginates. Measured
2026-12-28, string=diabetes, pageSize=25, recCount 3859:

    pageNumber 1  -> C0011849 Diabetes Mellitus
    pageNumber 2  -> C0271641 Malnutrition related diabetes mellitus
    pageNumber 3  -> C0856885 Diabetes reactivated
    pageNumber 40 -> C6108994 type 2 diabetes mellitus, domestic cat
    pageNumber 200 -> an empty page

and pageSize=200 answered with 200 records. So the tools send both: dropping
the page number would leave a caller on page one with no way past it, and
silently, because a parameter the service ignores still answers page one. What
WAS wrong: pageSize was capped at 25, an eighth of the page the service serves
by default, and /content/current/CUI/{cui} -- one concept, no paging in its
table -- was sent both parameters.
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


def test_search_asks_for_the_page_the_caller_asked_for():
    tool, response = _tool("umls_search_concepts", SEARCH_REPLY)
    with patch("tooluniverse.umls_tool.requests.get", return_value=response) as get:
        result = tool.run({"query": "diabetes", "pageNumber": 3})

    sent = get.call_args.kwargs["params"]
    assert sent["pageNumber"] == 3, "page 3 was not asked for, so page 1 came back"
    assert result["status"] == "success"
    assert result["metadata"]["query"]["pageNumber"] == 3
    assert "ignored_arguments" not in result["metadata"]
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
    assert "documents no paging" in result["metadata"]["ignored_note"]
    # A single-concept endpoint has no page to describe.
    assert "pagination" not in result["metadata"]


def test_the_sibling_search_tools_page_too():
    for name in ("icd_search_codes", "snomed_search_concepts", "loinc_search_codes"):
        tool, response = _tool(name, SEARCH_REPLY)
        with patch("tooluniverse.umls_tool.requests.get", return_value=response) as get:
            result = tool.run({"query": "diabetes", "pageNumber": 2})
        assert get.call_args.kwargs["params"]["pageNumber"] == 2, name
        assert "ignored_arguments" not in result["metadata"], name


def test_only_the_search_tools_advertise_paging():
    for tool in _CONFIGS:
        properties = tool["parameter"]["properties"]
        if tool["fields"]["endpoint"].startswith("/search"):
            assert properties["pageSize"]["maximum"] == 200, tool["name"]
            assert properties["pageNumber"]["minimum"] == 1, tool["name"]
        else:
            assert "pageSize" not in properties, tool["name"]
            assert "pageNumber" not in properties, tool["name"]


def test_a_page_size_past_the_maximum_is_refused_rather_than_quietly_lowered():
    """The schema caps pageSize at 200, so a larger number is a mistake.

    Lowering it in silence is what this file exists to stop: the caller would
    be told nothing and would read 200 of the records they asked 5000 for.
    """
    tool, response = _tool("umls_search_concepts", SEARCH_REPLY)
    with patch("tooluniverse.umls_tool.requests.get", return_value=response) as get:
        result = tool.run({"query": "diabetes", "pageSize": 5000})
    get.assert_not_called()
    assert result["status"] == "error"
    assert "1 to 200" in result["error"]


def test_page_number_zero_is_refused_the_same_way():
    tool, response = _tool("umls_search_concepts", SEARCH_REPLY)
    with patch("tooluniverse.umls_tool.requests.get", return_value=response) as get:
        result = tool.run({"query": "diabetes", "pageNumber": 0})
    get.assert_not_called()
    assert result["status"] == "error"
    assert result["parameter"] == "pageNumber"


def test_a_page_size_that_is_not_a_number_is_refused_without_a_request():
    tool, response = _tool("umls_search_concepts", SEARCH_REPLY)
    with patch("tooluniverse.umls_tool.requests.get", return_value=response) as get:
        result = tool.run({"query": "diabetes", "pageSize": "lots"})
    get.assert_not_called()
    assert result["status"] == "error"
    assert "1 to 200" in result["error"]
