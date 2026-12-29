"""BioPortal sends the caller's own key when they have one.

Every data.bioontology.org call needs an API key, and BioPortal counts
requests per key. All four BioPortal tools used to send one key written into
the module, so every ToolUniverse installation in the world drew on the same
allowance and a caller with their own key had no way to use it.

BIOPORTAL_API_KEY -- a request-scoped credential, or the environment variable
-- now replaces it. The built-in key is still the fallback, so nothing that
worked before stops working. The key itself never appears in these tests: a
stand-in is injected and only compared against itself.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import tooluniverse
from tooluniverse.bioportal_tool import BioPortalTool

_CONFIGS = json.loads(
    (
        Path(tooluniverse.__file__).resolve().parent / "data" / "bioportal_tools.json"
    ).read_text()
)
_BY_NAME = {tool["name"]: tool for tool in _CONFIGS}

CALLER_KEY = "caller-own-key-not-the-shared-one"

# Recorded from a real data.bioontology.org/search answer for
# query=melanoma&ontologies=DOID (2026-12-28), trimmed to two of the 65 hits.
SEARCH_REPLY = {
    "page": 1,
    "pageCount": 22,
    "totalCount": 65,
    "collection": [
        {
            "@id": "http://purl.obolibrary.org/obo/DOID_1909",
            "prefLabel": "melanoma",
            "synonym": ["malignant melanoma"],
            "definition": [
                "A cell type cancer that has_material_basis_in melanocytes."
            ],
            "matchType": "prefLabel",
        },
        {
            "@id": "http://purl.obolibrary.org/obo/DOID_4160",
            "prefLabel": "meningeal melanoma",
            "synonym": [],
            "definition": [],
            "matchType": "prefLabel",
        },
    ],
}


def _tool(name, caller_key=None):
    tool = BioPortalTool(_BY_NAME[name])
    tool.credential = lambda key, fallback=None: (
        caller_key if key == "BIOPORTAL_API_KEY" else None
    )
    return tool


def _response(payload, status=200):
    response = MagicMock(status_code=status)
    response.json.return_value = payload
    return response


def test_search_sends_the_callers_key_rather_than_the_shared_one():
    tool = _tool("BioPortal_search_ontology_terms", CALLER_KEY)
    with patch(
        "tooluniverse.bioportal_tool.requests.get",
        return_value=_response(SEARCH_REPLY),
    ) as get:
        result = tool.run({"query": "melanoma", "ontologies": "DOID", "page_size": 2})

    assert get.call_args.kwargs["params"]["apikey"] == CALLER_KEY
    assert result["status"] == "success"
    assert result["metadata"]["total_count"] == 65


def test_without_a_caller_key_the_shared_fallback_still_works():
    tool = _tool("BioPortal_search_ontology_terms", caller_key=None)
    with patch(
        "tooluniverse.bioportal_tool.requests.get",
        return_value=_response(SEARCH_REPLY),
    ) as get:
        result = tool.run({"query": "melanoma", "ontologies": "DOID", "page_size": 2})

    sent = get.call_args.kwargs["params"]["apikey"]
    assert sent and sent != CALLER_KEY
    assert result["status"] == "success"


@pytest.mark.parametrize(
    "name",
    [
        "BioPortal_get_concept",
        "BioPortal_get_hierarchy",
    ],
)
def test_the_sibling_get_operations_send_the_callers_key_too(name):
    tool = _tool(name, CALLER_KEY)
    with patch(
        "tooluniverse.bioportal_tool.requests.get",
        return_value=_response({"prefLabel": "melanoma", "collection": []}),
    ) as get:
        tool.run(
            {
                "ontology": "DOID",
                "concept_id": "http://purl.obolibrary.org/obo/DOID_1909",
                "relation": "children",
            }
        )

    assert get.call_args.kwargs["params"]["apikey"] == CALLER_KEY


def test_the_annotator_sends_the_callers_key_too():
    tool = _tool("BioPortal_annotate_text", CALLER_KEY)
    with patch(
        "tooluniverse.bioportal_tool.requests.post", return_value=_response([])
    ) as post:
        tool.run({"text": "Melanoma is a malignant tumor of melanocytes"})

    assert post.call_args.kwargs["data"]["apikey"] == CALLER_KEY


def test_a_refused_key_says_which_key_was_used_and_where_to_get_one():
    tool = _tool("BioPortal_search_ontology_terms", caller_key=None)
    refused = MagicMock(status_code=401)
    refused.raise_for_status.side_effect = __import__("requests").exceptions.HTTPError(
        response=refused
    )
    with patch("tooluniverse.bioportal_tool.requests.get", return_value=refused):
        result = tool.run({"query": "melanoma"})

    assert result["status"] == "error"
    assert "BIOPORTAL_API_KEY" in result["error"]
    assert "shared fallback key" in result["api_key_source"]


def test_being_rate_limited_names_the_shared_allowance():
    tool = _tool("BioPortal_search_ontology_terms", caller_key=None)
    limited = MagicMock(status_code=429)
    limited.raise_for_status.side_effect = __import__("requests").exceptions.HTTPError(
        response=limited
    )
    with patch("tooluniverse.bioportal_tool.requests.get", return_value=limited):
        result = tool.run({"query": "melanoma"})

    assert result["status"] == "error"
    assert "rate limit" in result["error"]
    assert "shared fallback key" in result["api_key_source"]


def test_every_bioportal_tool_declares_the_key_and_says_the_fallback_is_shared():
    for tool in _CONFIGS:
        assert tool.get("optional_api_keys") == ["BIOPORTAL_API_KEY"], tool["name"]
        assert "BIOPORTAL_API_KEY" in tool["description"], tool["name"]
        assert "shared" in tool["description"], tool["name"]
    declared = [
        t for t in _CONFIGS if "BIOPORTAL_API_KEY" in (t.get("api_key_info") or {})
    ]
    # gen_api_key_catalog.py wants exactly one api_key_info entry per key.
    assert len(declared) == 1
