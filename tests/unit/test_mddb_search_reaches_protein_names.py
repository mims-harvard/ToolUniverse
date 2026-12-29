"""MDDB_search_projects promised a protein-name search `search=` cannot do.

The tool's description offers a search "by protein name or PDB id", and sent
only `search=<query>`. MDDB's `search` argument covers NAME, DESCRIPTION,
AUTHORS, GROUPS and REFERENCES -- not DOMAINS, which is where MDDB keeps
protein names. Measured 2026-12-28 by filteredCount:

    search=carbonic anhydrase                          0
    filter=metadata.DOMAINS=ct='carbonic anhydrase'  364
    filter=metadata.DOMAINS=ct='kinase'             1139

MD-A00001 ("MoDEL 12CA"), whose DOMAINS carry "Carbonic anhydrase 2", is in
the second set and not the first, so the tool reported "No MDDB projects
matching 'carbonic anhydrase'" about a database holding 364 of them.

The same file asserted in two places that MDDB answers a zero-match search
with a bare HTTP 500. That is stale: the zero-match search above is HTTP 200
with {"filteredCount": 0, "projects": []}, and the error the tool produced came
from its own empty-list branch. A 500 is a server error again.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.mddb_tool import MDDBTool

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "mddb_tools.json"
)

NO_MATCH = {"filteredCount": 0, "totalMdsCount": 0, "projects": []}

# MD-A00001 as the domain-filtered listing returned it, trimmed.
DOMAIN_MATCH = {
    "filteredCount": 364,
    "totalMdsCount": None,
    "projects": [
        {
            "accession": "MD-A00001",
            "metadata": {
                "NAME": "MoDEL 12CA",
                "PDBIDS": ["12CA"],
                "DESCRIPTION": "MoDEL simulation",
                "DOMAINS": ["Carbonic anhydrase 2", "Alpha-carbonic anhydrase"],
                "REFERENCES": ["P00918"],
                "FF": ["Amber Parm99"],
                "PROGRAM": "Amber",
            },
        }
    ],
}


def _config(name="MDDB_search_projects"):
    for entry in json.loads(CONFIG.read_text(encoding="utf-8")):
        if entry.get("name") == name:
            return entry
    raise AssertionError(f"{name} is not declared in {CONFIG.name}")


def _response(status_code, payload=None):
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload
    if status_code >= 400:
        import requests

        error = requests.exceptions.HTTPError(response=response)
        response.raise_for_status.side_effect = error
    else:
        response.raise_for_status.return_value = None
    return response


def _run(arguments, responses):
    with patch(
        "tooluniverse.mddb_tool.requests.get", side_effect=responses
    ) as requests_get:
        return MDDBTool(_config()).run(arguments), requests_get


def test_a_protein_name_search_retries_against_the_domain_metadata():
    """Zero from `search` is not zero from MDDB."""
    result, requests_get = _run(
        {"query": "carbonic anhydrase", "limit": 3},
        [_response(200, NO_MATCH), _response(200, DOMAIN_MATCH)],
    )

    assert result["status"] == "success", result.get("error")
    assert requests_get.call_count == 2, "the second pass was never made"
    retry_params = requests_get.call_args_list[1].kwargs["params"]
    assert retry_params["filter"] == "metadata.DOMAINS=ct='carbonic anhydrase'"
    assert [row["accession"] for row in result["data"]] == ["MD-A00001"]


def test_the_retry_says_it_was_a_retry_and_what_matched():
    """A row named "MoDEL 12CA" looks like a wrong answer without `domains`."""
    result, _ = _run(
        {"query": "carbonic anhydrase"},
        [_response(200, NO_MATCH), _response(200, DOMAIN_MATCH)],
    )

    metadata = result["metadata"]
    assert metadata["matched_by"] == "metadata.DOMAINS"
    assert metadata["total_matching"] == 364
    assert metadata["returned"] == 1
    assert metadata["has_more"] is True
    assert result["data"][0]["domains"] == [
        "Carbonic anhydrase 2",
        "Alpha-carbonic anhydrase",
    ]


def test_a_search_that_matches_is_not_retried():
    """The domain pass is a fallback, not a second opinion."""
    hit = {
        "filteredCount": 1,
        "projects": [{"accession": "MD-A00042", "metadata": {"NAME": "kinase run"}}],
    }
    result, requests_get = _run({"query": "kinase"}, [_response(200, hit)])

    assert requests_get.call_count == 1
    assert result["metadata"]["matched_by"] == "search"
    assert result["metadata"]["total_matching"] == 1


def test_both_passes_empty_says_both_were_tried():
    result, requests_get = _run(
        {"query": "zzzznotathing"},
        [_response(200, NO_MATCH), _response(200, NO_MATCH)],
    )

    assert requests_get.call_count == 2
    assert result["status"] == "error"
    assert "metadata.DOMAINS" in result["error"]


def test_a_server_error_is_reported_as_a_server_error():
    """HTTP 500 no longer doubles as "no matching projects"."""
    result, _ = _run({"query": "carbonic anhydrase"}, [_response(500)])

    assert result["status"] == "error"
    assert "500" in result["error"]
    assert "No MDDB projects" not in result["error"]


def test_the_module_no_longer_asserts_that_a_zero_match_is_a_500():
    """The stale claim lived in prose as well as in the branch."""
    source = (
        Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "mddb_tool.py"
    ).read_text(encoding="utf-8")
    assert "HTTP 500 for both" not in source
    assert "returns HTTP 500" not in source


def test_a_query_that_would_break_the_filter_grammar_is_refused():
    """The domain filter quotes its value; an apostrophe ends the quote."""
    result, requests_get = _run({"query": "Parkinson's"}, [])

    assert result["status"] == "error"
    assert "apostrophe" in result["error"]
    assert requests_get.call_count == 0, "a broken filter reached MDDB"


def test_the_domain_field_is_declared():
    properties = _config()["return_schema"]["oneOf"][0]["items"]["properties"]
    assert "domains" in properties
