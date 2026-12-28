"""OPM returns one record for a group of structures, under the code asked for."""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from tooluniverse.membrane_topology_tool import OPMTool

pytestmark = pytest.mark.unit

CONFIG = next(
    one
    for one in json.loads(
        (
            Path(__file__).parents[2]
            / "src/tooluniverse/data/membrane_topology_tools.json"
        ).read_text()
    )
    if one["name"] == "OPM_search_structures"
)
# Recorded on 2026-12-28: record 945 is 2j8c, and 1pcr itself has 2.65 A.
OWN = {945: "2j8c", 77: "1uaz"}
RECORD = {"id": 945, "resolution": "1.87", "thickness": 31.8, "tilt": 2}


def _run(query, hit, detail=None):
    sent = []

    def get(url, params=None, timeout=None):
        sent.append(url)
        if url.endswith("/primary_structures"):
            body = {"total_objects": 1, "objects": hit}
        else:
            number = int(url.rsplit("/", 1)[1])
            body = detail or {"id": number, "pdbid": OWN[number]}
        return Mock(status_code=200, json=Mock(return_value=body))

    with patch("tooluniverse.membrane_topology_tool.requests.get", side_effect=get):
        return OPMTool(CONFIG).run({"query": query}), sent


@pytest.mark.parametrize("query", ["1pcr", "1PCR", " 1pcr "])
def test_the_values_are_given_under_the_structure_they_belong_to(query):
    result, _ = _run(query, [{**RECORD, "pdbid": "1pcr"}])
    row = result["data"][0]
    assert (row["pdb_id"], row["matched_pdb_id"]) == ("2j8c", "1pcr")
    assert row["resolution_angstrom"] == "1.87"
    assert "2j8c" in result["metadata"]["note"]


def test_a_structure_with_values_of_its_own_keeps_its_code():
    result, _ = _run("1uaz", [{"id": 77, "pdbid": "1uaz", "resolution": "3.4"}])
    row = result["data"][0]
    assert (row["pdb_id"], row["matched_pdb_id"]) == ("1uaz", None)


def test_a_search_by_name_needs_no_second_request():
    result, sent = _run("photosynthetic", [{**RECORD, "pdbid": "2j8c"}])
    assert result["data"][0]["pdb_id"] == "2j8c" and len(sent) == 1


@pytest.mark.parametrize("detail", [{"message": "x"}, {"id": 1, "pdbid": "1abc"}])
def test_values_whose_structure_is_not_confirmed_are_not_given(detail):
    result, _ = _run("1pcr", [{**RECORD, "pdbid": "1pcr"}], detail)
    assert result["status"] == "error" and "data" not in result


def test_an_answer_without_a_list_does_not_say_there_is_no_structure():
    result, _ = _run("rhodopsin", None)
    assert result["status"] == "error" and "did not answer" in result["error"]
