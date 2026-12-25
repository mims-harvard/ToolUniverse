"""BindingDB sends every measurement of a target at once: 29,568 for EGFR.

The tools return one page, strongest first, and say how many there are.
"""

from unittest.mock import patch

import pytest

from tooluniverse.bindingdb_tool import DEFAULT_AFFINITY_LIMIT, BindingDBTool

pytestmark = pytest.mark.unit


def _run(operation, arguments, values):
    tool = BindingDBTool({"name": "x", "fields": {"operation": operation}})
    rows = [{"monomerid": str(i), "affinity": v} for i, v in enumerate(values)]
    with patch(
        "tooluniverse.bindingdb_tool._http_get",
        return_value={"getLindsByUniprotsResponse": {"affinities": rows}},
    ):
        return tool.run(arguments)["data"]


@pytest.mark.parametrize(
    "operation, arguments",
    [
        ("get_ligands_by_uniprot", {"uniprot_id": "P00533"}),
        ("get_ligands_by_uniprots", {"uniprot_ids": "P00533,P15056"}),
        ("get_ligands_by_pdb", {"pdb_ids": "1Q0L"}),
        ("search_by_target", {"query": "P00533"}),
    ],
)
def test_a_page_says_how_many_there_are(operation, arguments):
    values = [str(n) for n in range(500, 0, -1)]
    data = _run(operation, arguments, values)
    assert data["returned"] == len(data["affinities"]) == DEFAULT_AFFINITY_LIMIT
    assert data["total_affinities"] == 500
    assert data["has_more"] is True
    assert data["next_offset"] == DEFAULT_AFFINITY_LIMIT
    assert "100 of 500" in data["note"]
    assert data["affinities"][0]["affinity"] == "1"

    last = _run(operation, {**arguments, "limit": 30, "offset": 480}, values)
    assert last["returned"] == 20
    assert last["has_more"] is False
    assert last["next_offset"] is None
    assert "note" not in last


def test_strongest_first_and_bounds_after_measured_values():
    data = _run(
        "get_ligands_by_uniprot",
        {"uniprot_id": "P00533"},
        [">2500", "2e+05", " 40", "<0.5", "0.000", ">1", "0.006"],
    )
    assert [r["affinity"] for r in data["affinities"]] == [
        "0.006",
        "<0.5",
        " 40",
        "2e+05",
        ">1",
        ">2500",
        "0.000",
    ]


def test_a_large_limit_returns_everything():
    data = _run(
        "get_ligands_by_uniprot",
        {"uniprot_id": "P00533", "limit": 100000},
        ["1"] * 700,
    )
    assert data["returned"] == 700
    assert data["has_more"] is False


def test_an_offset_past_the_end_says_so_rather_than_nothing_found():
    data = _run(
        "get_ligands_by_uniprot", {"uniprot_id": "P00533", "offset": 900}, ["1"] * 700
    )
    assert data["affinities"] == []
    assert data["total_affinities"] == 700
    assert "past the end" in data["note"]
    assert "no matching records" not in data["note"]
