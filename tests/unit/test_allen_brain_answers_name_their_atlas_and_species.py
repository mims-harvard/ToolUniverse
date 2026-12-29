"""An Allen answer must say which atlas and which species it is about.

Allen holds 17 structure graphs and a structure id is only unique inside one
of them (acronym 'CA1' matches nine structures across the adult mouse,
developing mouse and human atlases), while an Allen product id fixes the
species of an expression dataset (product 2 is Human Brain Microarray). All
network access is mocked.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.allen_brain_tool import AllenBrainTool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[2]
CONFIGS = {
    item["name"]: item
    for item in json.loads(
        (ROOT / "src/tooluniverse/data/allen_brain_tools.json").read_text()
    )
}


def _fake_query(rows, captured):
    def query(criteria, num_rows=50, start_row=0, include=None):
        captured.append(
            {
                "criteria": criteria,
                "num_rows": num_rows,
                "start_row": start_row,
                "include": include,
            }
        )
        return {
            "success": True,
            "msg": rows,
            "total_rows": len(rows),
            "num_rows": len(rows),
            "start_row": start_row,
        }

    return query


def test_structure_search_can_be_restricted_to_one_species(monkeypatch):
    """species='human' must reach the service as a graph filter."""
    captured = []
    tool = AllenBrainTool(CONFIGS["AllenBrain_search_structures"])
    monkeypatch.setattr(
        tool,
        "_make_rma_query",
        _fake_query([{"id": 4254, "acronym": "CA1", "graph_id": 10}], captured),
    )

    result = tool.run({"acronym": "CA1", "species": "human"})

    assert result["status"] == "success"
    criteria = captured[0]["criteria"]
    # Allen's human graphs: Human Brain: ISH Sampling (3), Human Brain Atlas
    # (10), Developing Human Brain Atlas (16), Developing Human Brain: ISH
    # Sampling (121136656), Cortical Layers for Human Cell Types (573995413).
    assert "[graph_id$in3,10,16,121136656,573995413]" in criteria
    assert result["metadata"]["graph_filter"] == {
        "species": "human",
        "graph_ids": [3, 10, 16, 121136656, 573995413],
    }


def test_structure_search_can_be_restricted_to_one_graph(monkeypatch):
    captured = []
    tool = AllenBrainTool(CONFIGS["AllenBrain_search_structures"])
    monkeypatch.setattr(
        tool,
        "_make_rma_query",
        _fake_query([{"id": 382, "acronym": "CA1", "graph_id": 1}], captured),
    )

    result = tool.run({"acronym": "CA1", "graph_id": 1})

    assert result["status"] == "success"
    assert "[graph_id$eq1]" in captured[0]["criteria"]


def test_structure_search_names_every_atlas_on_the_page(monkeypatch):
    """A mixed page must say that it mixes mouse and human structures."""
    captured = []
    tool = AllenBrainTool(CONFIGS["AllenBrain_search_structures"])
    monkeypatch.setattr(
        tool,
        "_make_rma_query",
        _fake_query(
            [
                {"id": 382, "acronym": "CA1", "graph_id": 1},
                {"id": 4254, "acronym": "CA1", "graph_id": 10},
            ],
            captured,
        ),
    )

    result = tool.run({"acronym": "CA1"})

    graphs = result["metadata"]["structure_graphs_on_page"]
    assert [g["structure_graph_name"] for g in graphs] == [
        "Mouse Brain Atlas",
        "Human Brain Atlas",
    ]
    assert [g["species"] for g in graphs] == ["mouse", "human"]
    assert result["data"][0]["structure_graph"]["species"] == "mouse"
    assert result["data"][1]["structure_graph"]["species"] == "human"


def test_structure_lookup_names_the_atlas_the_id_belongs_to(monkeypatch):
    """12117 is a Developing Human Brain Atlas region, not a mouse one."""
    captured = []
    tool = AllenBrainTool(CONFIGS["AllenBrain_get_structure"])
    monkeypatch.setattr(
        tool,
        "_make_rma_query",
        _fake_query(
            [
                {
                    "id": 12117,
                    "acronym": "IFG",
                    "name": "inferior frontal gyrus",
                    "graph_id": 16,
                }
            ],
            captured,
        ),
    )

    result = tool.run({"structure_id": 12117})

    assert result["status"] == "success"
    assert result["data"]["structure_graph"] == {
        "graph_id": 16,
        "structure_graph_name": "Developing Human Brain Atlas",
        "species": "human",
    }
    assert result["metadata"]["structure_graph"]["species"] == "human"


def test_species_that_no_allen_graph_uses_is_refused(monkeypatch):
    tool = AllenBrainTool(CONFIGS["AllenBrain_search_structures"])

    def unreachable(*args, **kwargs):  # pragma: no cover - must not be called
        raise AssertionError("the service must not be queried for a bad species")

    monkeypatch.setattr(tool, "_make_rma_query", unreachable)
    result = tool.run({"acronym": "CA1", "species": "zebrafish"})

    assert result["status"] == "error"
    assert "zebrafish" in result["error"]


def test_expression_datasets_say_which_product_and_species_they_are_about(
    monkeypatch,
):
    """product_id=2 is Allen's HUMAN microarray; the answer must say so."""
    captured = []
    tool = AllenBrainTool(CONFIGS["AllenBrain_get_expression_datasets"])
    monkeypatch.setattr(
        tool,
        "_make_rma_query",
        _fake_query(
            [
                {
                    "id": 100116864,
                    "failed": False,
                    "genes": [{"acronym": "GAD1"}],
                    "products": [
                        {
                            "id": 2,
                            "name": "Human Brain Microarray",
                            "species": "Human",
                        }
                    ],
                }
            ],
            captured,
        ),
    )

    result = tool.run({"gene_acronym": "Gad1", "product_id": 2})

    # The product has to be asked for, or the answer cannot name the species.
    assert "products" in (captured[0]["include"] or "")
    metadata = result["metadata"]
    assert metadata["product_names"] == ["Human Brain Microarray"]
    assert metadata["product_species"] == ["Human"]
    assert metadata["gene_acronyms_matched"] == ["GAD1"]
    assert "GAD1" in metadata["gene_acronym_differs_from_request"]
