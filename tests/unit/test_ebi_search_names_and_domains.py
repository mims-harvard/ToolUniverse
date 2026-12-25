"""EBI Search: names it would silently ignore, and the domain list's size."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import ebi_search_tool
from tooluniverse.ebi_search_tool import EBISearchRESTTool

pytestmark = pytest.mark.unit

_TOOLS = {
    t["name"]: t
    for t in json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "src/tooluniverse/data/ebi_search_tools.json"
        ).read_text()
    )
}

_FIELDS = [
    {
        "id": name,
        "options": [
            {"name": "retrievable", "value": str(name != "TAXONOMY").lower()},
            {"name": "facet", "value": str(name == "TAXONOMY").lower()},
        ],
    }
    for name in ("acc", "descRecName", "TAXONOMY")
]


def _run(name, arguments, answer=None, fields=_FIELDS):
    searched = {}

    def get(url, params=None, timeout=None):
        response = MagicMock(status_code=200, url=url)
        response.raise_for_status.return_value = None
        if url.endswith("/uniprot") and not params.get("query"):
            response.json.return_value = {"domains": [{"fieldInfos": fields}]}
        else:
            searched["params"] = params
            response.json.return_value = answer
        return response

    ebi_search_tool._DOMAIN_FIELDS.clear()
    tool = EBISearchRESTTool(_TOOLS[name])
    with patch.object(tool.session, "get", get):
        return tool.run(arguments), searched


def test_a_field_the_domain_cannot_return_is_refused():
    result, searched = _run(
        "ebi_search_domain", {"domain": "uniprot", "query": "p53", "fields": "acc,name"}
    )
    assert result["status"] == "error"
    assert "name" in result["error"] and "descRecName" in result["error"]
    assert searched == {}


def test_a_facet_the_domain_does_not_have_is_refused():
    # EBI Search answers the unfiltered hit count for an unknown facet.
    result, _ = _run(
        "ebi_search_with_facets",
        {"domain": "uniprot", "query": "kinase", "facets": "BOGUS:9606"},
    )
    assert result["status"] == "error"
    assert "TAXONOMY" in result["error"]


def test_known_names_are_passed_through():
    answer = {"hitCount": 2, "entries": [{"acc": "P04637"}]}
    result, searched = _run(
        "ebi_search_domain",
        {"domain": "uniprot", "query": "p53", "fields": "acc,descRecName"},
        answer,
    )
    assert result["status"] == "success"
    assert searched["params"]["fields"] == "acc,descRecName"


def test_a_parent_domain_without_fields_is_not_second_guessed():
    answer = {"hitCount": 1, "entries": [{"id": "x"}]}
    result, searched = _run(
        "ebi_search_domain",
        {"domain": "uniprot", "query": "p53", "fields": "anything"},
        answer,
        fields=[],
    )
    assert result["status"] == "success"
    assert searched["params"]["fields"] == "anything"


@pytest.mark.parametrize(
    "arguments, message",
    [
        ({"size": 2000}, "size must be between 0 and 1000"),
        ({"start": 200000}, "start must be between 0 and 100000"),
    ],
)
def test_limits_the_service_enforces_are_stated(arguments, message):
    result, searched = _run(
        "ebi_search_domain", {"domain": "uniprot", "query": "p53", **arguments}
    )
    assert result["status"] == "error"
    assert message in result["error"]
    assert searched == {}


def test_the_schema_allows_what_the_service_allows():
    """The schema refused size 101-1000 before the tool could send it."""
    properties = _TOOLS["ebi_search_domain"]["parameter"]["properties"]
    assert properties["size"]["maximum"] == ebi_search_tool._MAX_SIZE
    assert properties["start"]["maximum"] == ebi_search_tool._MAX_START


def test_domain_list_keeps_the_tree_and_drops_the_field_lists():
    answer = {
        "domains": [
            {
                "id": "allebi",
                "name": "All results",
                "subdomains": [
                    {
                        "id": "uniprot",
                        "name": "UniProtKB",
                        "fieldInfos": _FIELDS,
                        "indexInfos": [
                            {"name": "Number of entries", "value": "250000000"}
                        ],
                    }
                ],
            }
        ]
    }
    result, _ = _run("ebi_list_domains", {}, answer)
    uniprot = result["data"][0]["subdomains"][0]
    assert uniprot["entries"] == "250000000"
    assert uniprot["field_count"] == 3
    assert "fieldInfos" not in json.dumps(result)
    assert result["total_domains"] == 2
