"""PubChem lists are paged and say how long they are.

Sizes on 2026-12-24: substances of Enamine 5,199,802 (88 MB in one answer),
confirmatory assays 493,768 (7 MB), patents of aspirin 111,537 (3 MB), assay
rows of aspirin 6,201 (2.4 MB).
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from tooluniverse.pubchem_tool import PubChemRESTTool

pytestmark = pytest.mark.unit

_CONFIG = (
    Path(__file__).resolve().parents[2] / "src/tooluniverse/data/pubchem_tools.json"
)


def _run(name, arguments, answer):
    calls = []

    def get(url, params=None, **_kwargs):
        calls.append((url, dict(params or {})))
        response = requests.Response()
        response.status_code, payload = answer(url, params or {})
        response._content = json.dumps(payload).encode()
        return response

    config = next(t for t in json.loads(_CONFIG.read_text()) if t["name"] == name)
    with patch("tooluniverse.pubchem_tool.requests.get", get):
        return PubChemRESTTool(config).run(arguments), calls


def _stored_list(url, params):
    if params.get("list_return") == "listkey":
        return 200, {"IdentifierList": {"ListKey": "77", "Size": 5199802}}
    start, count = params["listkey_start"], params["listkey_count"]
    return 200, {"IdentifierList": {"SID": list(range(start, start + count))}}


def test_a_vendor_catalogue_is_read_one_page_at_a_time():
    result, calls = _run(
        "PubChem_get_substances_by_source",
        {"source": "Enamine", "limit": 3, "offset": 6},
        _stored_list,
    )
    assert result["data"]["IdentifierList"]["SID"] == [6, 7, 8]
    assert result["metadata"]["total_results"] == 5199802
    assert result["metadata"]["next_offset"] == 9
    # The whole list is never asked for.
    assert all("list_return" in p or "listkey_count" in p for _, p in calls)


def test_a_refused_list_is_an_error():
    result, _ = _run(
        "PubChem_get_substances_by_source",
        {"source": "Nope"},
        lambda *_: (400, {"Fault": {"Message": "Invalid source name"}}),
    )
    assert result["status"] == "error"
    assert result["detail"] == "Invalid source name"


@pytest.mark.parametrize("held, more", [(9, True), (3, False)])
def test_a_structure_search_says_whether_it_was_cut(held, more):
    def answer(url, _params):
        count = int(url.rsplit("MaxRecords=", 1)[1])
        return 200, {"IdentifierList": {"CID": list(range(1, held + 1))[:count]}}

    result, _ = _run(
        "PubChem_search_compounds_by_substructure",
        {"smiles": "c1ccccc1", "max_results": 3},
        answer,
    )
    assert result["data"]["IdentifierList"]["CID"] == [1, 2, 3]
    assert result["metadata"]["has_more"] is more


def test_the_similarity_threshold_is_not_rounded_down():
    # 0.58 * 100 is 57.99999999999999.
    _, calls = _run(
        "PubChem_search_compounds_by_similarity",
        {"smiles": "CCO", "threshold": 0.58},
        lambda *_: (200, {"IdentifierList": {"CID": [702]}}),
    )
    assert "Threshold=58" in calls[0][0]


def test_long_cross_reference_lists_are_paged():
    info = {"CID": 2244, "RN": ["a", "b"], "PatentID": [f"US-{i}" for i in range(9)]}
    result, _ = _run(
        "PubChem_get_compound_xrefs_by_CID",
        {"cid": 2244, "xref_types": ["RN", "PatentID"], "limit": 4},
        lambda *_: (200, {"InformationList": {"Information": [info]}}),
    )
    page = result["data"]["InformationList"]["Information"][0]
    assert page["PatentID"] == ["US-0", "US-1", "US-2", "US-3"]
    assert page["RN"] == ["a", "b"]
    assert result["metadata"]["total_by_type"] == {"RN": 2, "PatentID": 9}
    assert result["metadata"]["next_offset"] == 4


def _assay_table(*_):
    rows = [["1", "Inactive", ""], ["2", "Active", "5743"], ["3", "Active", "5742"]]
    return 200, {
        "Table": {
            "Columns": {"Column": ["AID", "Activity Outcome", "Target GeneID"]},
            "Row": [{"Cell": r} for r in rows],
        }
    }


@pytest.mark.parametrize(
    "arguments, aids, total",
    [
        ({"limit": 1}, ["1"], 3),
        ({"activity_outcome": "Active"}, ["2", "3"], 2),
        ({"activity_outcome": "Active", "target_gene_id": 5743}, ["2"], 1),
    ],
)
def test_bioactivity_rows_are_filtered_and_paged(arguments, aids, total):
    result, _ = _run(
        "PubChem_get_compound_bioactivity", {"cid": 2244, **arguments}, _assay_table
    )
    assert [r["Cell"][0] for r in result["data"]["Table"]["Row"]] == aids
    assert result["metadata"]["total_results"] == total
