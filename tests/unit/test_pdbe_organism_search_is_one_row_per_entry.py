"""PDBeSearch_search_by_organism answers with structures, not with Solr rows.

PDBe's Solr index is entity-level: one structure with many matching chains is
many documents sharing one pdb_id. The organism search asked Solr for
``rows=limit`` and returned whatever came back, so a request for ten
structures was answered with ten copies of one entry. Measured live before the
fix: ``organism='Escherichia coli', query='70S ribosome', limit=10`` returned
8FTO ten times, reported as ``returned: 10``.

It also sorted purely by resolution, which ignores the keyword entirely -- the
same defect already repaired in the sibling ``search_structures`` path.

HTTP is mocked.
"""

from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.pdbe_search_tool import PDBeSearchTool

pytestmark = pytest.mark.unit


def _tool() -> PDBeSearchTool:
    return PDBeSearchTool(
        {
            "name": "PDBeSearch_search_by_organism",
            "fields": {"endpoint_type": "search_by_organism"},
        }
    )


def _response(docs: List[Dict[str, Any]], total: int) -> MagicMock:
    response = MagicMock()
    response.json.return_value = {"response": {"numFound": total, "docs": docs}}
    response.raise_for_status.return_value = None
    return response


def _entity_rows() -> List[Dict[str, Any]]:
    """One structure contributing ten chains, then three other structures."""
    rows = [
        {"pdb_id": "8fto", "title": f"E. coli 70S ribosome chain {i}"}
        for i in range(10)
    ]
    rows += [
        {"pdb_id": "1eg0", "title": "11.5 A CRYO-EM MAP OF THE E.COLI 70S RIBOSOME"},
        {"pdb_id": "1t1o", "title": "Components of the control 70S ribosome"},
        {"pdb_id": "5zey", "title": "Trans-translation state 70S ribosome"},
    ]
    return rows


def test_one_structure_is_not_returned_as_many_results():
    with patch(
        "tooluniverse.pdbe_search_tool.requests.get",
        return_value=_response(_entity_rows(), total=13),
    ):
        result = _tool().run(
            {"organism": "Escherichia coli", "query": "70S ribosome", "limit": 4}
        )

    assert result["status"] == "success"
    returned_ids = [item["pdb_id"] for item in result["data"]]
    assert returned_ids == ["8fto", "1eg0", "1t1o", "5zey"]
    assert len(returned_ids) == len(set(returned_ids))
    assert result["metadata"]["returned"] == 4


def test_start_is_an_offset_into_unique_entries():
    with patch(
        "tooluniverse.pdbe_search_tool.requests.get",
        return_value=_response(_entity_rows(), total=13),
    ):
        result = _tool().run(
            {
                "organism": "Escherichia coli",
                "query": "70S ribosome",
                "limit": 2,
                "start": 1,
            }
        )

    assert [item["pdb_id"] for item in result["data"]] == ["1eg0", "1t1o"]


def test_ordering_is_relevance_first_with_resolution_available():
    def _sort(arguments):
        with patch(
            "tooluniverse.pdbe_search_tool.requests.get",
            return_value=_response([{"pdb_id": "1aaa"}], total=1),
        ) as get:
            assert _tool().run(arguments)["status"] == "success"
        return get.call_args.kwargs["params"]["sort"]

    base = {"organism": "Escherichia coli", "query": "70S ribosome"}
    assert _sort(base) == "score desc,resolution asc,pdb_id asc"
    assert _sort({**base, "sort_by": "resolution"}) == "resolution asc,pdb_id asc"


def test_entity_level_total_is_labelled_as_such():
    with patch(
        "tooluniverse.pdbe_search_tool.requests.get",
        return_value=_response(_entity_rows(), total=9788),
    ):
        result = _tool().run(
            {"organism": "Escherichia coli", "query": "70S ribosome", "limit": 4}
        )

    assert result["metadata"]["total_found"] == 9788
    assert "not unique PDB entries" in result["metadata"]["total_found_note"]


def test_exhausted_scan_budget_is_disclosed_instead_of_a_silent_short_page():
    duplicates = [{"pdb_id": "8fto"}] * 3
    with patch(
        "tooluniverse.pdbe_search_tool.requests.get",
        return_value=_response(duplicates, total=9788),
    ):
        result = _tool().run(
            {
                "organism": "Escherichia coli",
                "query": "70S ribosome",
                "limit": 5,
                "max_rows_scanned": 3,
            }
        )

    assert len(result["data"]) == 1
    assert result["metadata"]["page_complete"] is False
    assert result["metadata"]["scan_limit_reached"] is True
    assert "Increase max_rows_scanned" in result["metadata"]["warning"]
