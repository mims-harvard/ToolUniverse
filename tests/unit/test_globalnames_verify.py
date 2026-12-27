"""Unit tests for the Global Names Verifier tool.

GlobalNamesTool reconciles scientific names against 100+ taxonomic data
sources. These tests mock the HTTP layer so they run offline and assert the
field mapping, the request body construction (pipe-split names, data-source
restriction, all_matches), and that failures return an error dict rather than
raising.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.globalnames_tool import GlobalNamesTool

pytestmark = pytest.mark.unit


VERIFY_CONFIG = {
    "type": "GlobalNamesTool",
    "name": "GlobalNames_verify",
    "description": "Reconcile scientific names",
    "parameter": {
        "type": "object",
        "properties": {
            "names": {"type": "string"},
            "data_sources": {"type": "string"},
            "all_matches": {"type": "boolean"},
        },
        "required": ["names"],
    },
    "fields": {"operation": "verify"},
}

SOURCES_CONFIG = {
    "type": "GlobalNamesTool",
    "name": "GlobalNames_data_sources",
    "description": "List data sources",
    "parameter": {"type": "object", "properties": {"query": {"type": "string"}}},
    "fields": {"operation": "data_sources"},
}


def _best(name):
    return {
        "dataSourceId": 1,
        "dataSourceTitleShort": "Catalogue of Life",
        "recordId": "4CGXP",
        "outlink": "https://www.catalogueoflife.org/data/taxon/4CGXP",
        "matchedName": f"{name} (Linnaeus, 1758)",
        "matchedCanonicalFull": name,
        "currentName": f"{name} (Linnaeus, 1758)",
        "currentCanonicalFull": name,
        "taxonomicStatus": "Accepted",
        "isSynonym": False,
        "classificationPath": "Animalia|Chordata|Mammalia",
        "classificationRanks": "kingdom|phylum|class",
        "editDistance": 0,
    }


def _verify_payload(names):
    return {
        "metadata": {"namesNumber": len(names)},
        "names": [
            {
                "name": n,
                "matchType": "Exact",
                "bestResult": _best(n),
                "dataSourcesNum": 31,
                "results": [
                    _best(n),
                    {
                        "dataSourceId": 11,
                        "dataSourceTitleShort": "GBIF",
                        "matchedCanonicalFull": n,
                        "currentCanonicalFull": n,
                        "taxonomicStatus": "Accepted",
                    },
                ],
            }
            for n in names
        ],
    }


def _mock_requests(payload, method="post"):
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    requests_mod = MagicMock()
    getattr(requests_mod, method).return_value = response
    # Keep the exception classes real so except clauses still match.
    import requests as real_requests

    requests_mod.exceptions = real_requests.exceptions
    return requests_mod, response


def test_verify_maps_best_result_fields():
    requests_mod, _ = _mock_requests(_verify_payload(["Panthera leo"]))
    with patch("tooluniverse.globalnames_tool.requests", requests_mod):
        result = GlobalNamesTool(dict(VERIFY_CONFIG)).run({"names": "Panthera leo"})

    assert result["status"] == "success"
    row = result["data"][0]
    assert row["query_name"] == "Panthera leo"
    assert row["match_type"] == "Exact"
    assert row["current_canonical"] == "Panthera leo"
    assert row["taxonomic_status"] == "Accepted"
    assert row["is_synonym"] is False
    assert row["data_source"] == "Catalogue of Life"
    assert row["classification_path"].startswith("Animalia")
    assert row["num_data_sources"] == 31
    # Without all_matches the alternative list is not attached.
    assert "all_matches" not in row


def test_pipe_separated_names_sent_as_list():
    requests_mod, _ = _mock_requests(_verify_payload(["Homo sapiens", "Puma concolor"]))
    with patch("tooluniverse.globalnames_tool.requests", requests_mod):
        result = GlobalNamesTool(dict(VERIFY_CONFIG)).run(
            {"names": "Homo sapiens|Puma concolor"}
        )
    body = requests_mod.post.call_args.kwargs["json"]
    assert body["nameStrings"] == ["Homo sapiens", "Puma concolor"]
    assert body["withCapitalization"] is True
    assert len(result["data"]) == 2


def test_data_sources_restriction_passed_in_body():
    requests_mod, _ = _mock_requests(_verify_payload(["Felis catus"]))
    with patch("tooluniverse.globalnames_tool.requests", requests_mod):
        result = GlobalNamesTool(dict(VERIFY_CONFIG)).run(
            {"names": "Felis catus", "data_sources": "1, 11"}
        )
    body = requests_mod.post.call_args.kwargs["json"]
    assert body["dataSources"] == [1, 11]
    assert result["metadata"]["restricted_data_sources"] == [1, 11]


def test_all_matches_attaches_capped_alternatives():
    requests_mod, _ = _mock_requests(_verify_payload(["Panthera leo"]))
    with patch("tooluniverse.globalnames_tool.requests", requests_mod):
        result = GlobalNamesTool(dict(VERIFY_CONFIG)).run(
            {"names": "Panthera leo", "all_matches": True}
        )
    body = requests_mod.post.call_args.kwargs["json"]
    assert body["withAllMatches"] is True
    row = result["data"][0]
    assert isinstance(row["all_matches"], list)
    assert {m["data_source"] for m in row["all_matches"]} == {
        "Catalogue of Life",
        "GBIF",
    }


def test_missing_names_is_error_not_raise():
    tool = GlobalNamesTool(dict(VERIFY_CONFIG))
    assert tool.run({"names": "  "})["status"] == "error"
    assert tool.run({})["status"] == "error"


def test_non_integer_data_sources_rejected():
    tool = GlobalNamesTool(dict(VERIFY_CONFIG))
    result = tool.run({"names": "Felis catus", "data_sources": "cat"})
    assert result["status"] == "error"
    assert "integer" in result["error"]


def test_upstream_failure_returns_error_dict():
    requests_mod, response = _mock_requests(_verify_payload(["X"]))
    response.raise_for_status.side_effect = RuntimeError("boom")
    with patch("tooluniverse.globalnames_tool.requests", requests_mod):
        result = GlobalNamesTool(dict(VERIFY_CONFIG)).run({"names": "Felis catus"})
    assert result["status"] == "error"
    assert "Unexpected error" in result["error"]


def test_data_sources_op_filters_by_title():
    payload = [
        {
            "id": 1,
            "title": "Catalogue of Life",
            "recordCount": 5432444,
            "curation": "Curated",
            "isOutlinkReady": True,
            "updatedAt": "2026-10-26",
        },
        {
            "id": 11,
            "title": "Global Biodiversity Information Facility Backbone Taxonomy",
            "recordCount": 7746724,
            "curation": "AutoCurated",
            "isOutlinkReady": True,
            "updatedAt": "2026-01-01",
        },
    ]
    requests_mod, _ = _mock_requests(payload, method="get")
    with patch("tooluniverse.globalnames_tool.requests", requests_mod):
        result = GlobalNamesTool(dict(SOURCES_CONFIG)).run({"query": "biodiversity"})
    assert result["status"] == "success"
    assert len(result["data"]) == 1
    assert result["data"][0]["id"] == 11
    assert result["metadata"]["total_sources"] == 1


def test_data_sources_op_returns_all_when_unfiltered():
    payload = [{"id": 1, "title": "Catalogue of Life"}]
    requests_mod, _ = _mock_requests(payload, method="get")
    with patch("tooluniverse.globalnames_tool.requests", requests_mod):
        result = GlobalNamesTool(dict(SOURCES_CONFIG)).run({})
    assert len(result["data"]) == 1


def test_unknown_operation_is_error():
    config = dict(VERIFY_CONFIG)
    config["fields"] = {"operation": "bogus"}
    result = GlobalNamesTool(config).run({"names": "Felis catus"})
    assert result["status"] == "error"
    assert "Unknown operation" in result["error"]


@pytest.mark.parametrize(
    "tool_name", ["GlobalNames_verify", "GlobalNames_data_sources"]
)
def test_config_uses_oneof_envelope_with_required_error(tool_name):
    path = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "tooluniverse"
        / "data"
        / "globalnames_tools.json"
    )
    tools = {t["name"]: t for t in json.loads(path.read_text())}
    schema = tools[tool_name]["return_schema"]
    assert "oneOf" in schema
    error_branch = next(b for b in schema["oneOf"] if b.get("required") == ["error"])
    assert error_branch["properties"]["error"]["type"] == "string"
    # operation must be a fixed field, never a required caller parameter.
    assert "operation" not in tools[tool_name]["parameter"].get("required", [])
