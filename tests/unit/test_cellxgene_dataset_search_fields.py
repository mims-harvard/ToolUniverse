"""CxGDisc_search_datasets says what the datasets it found contain.

The Discover index serves the assay, the annotated cell types, the suspension
type, the primary cell count and the mean genes per cell for every dataset.
The search reported the tissue, the disease and the organism and dropped the
rest -- cell_type among them, which is one of its own filters, so a search for
"T cell" returned datasets with no indication of a T cell in them. The same
filter matched any label merely containing the text, so "goblet cell" and
"myofibroblast cell" answered for "T cell" as well.
"""

import json

import pytest

from tooluniverse import cellxgene_discovery_tool as cxg

pytestmark = pytest.mark.unit


def term(label):
    return {"label": label, "ontology_term_id": f"X:{label}"}


INDEX = [
    {
        "id": "d-tcell",
        "name": "Immune atlas",
        "cell_count": 2000,
        "primary_cell_count": 1500,
        "is_primary_data": "BOTH",
        "mean_genes_per_cell": 1758.35,
        "collection_id": "c-1",
        "tissue": [term("lung")],
        "disease": [term("normal")],
        "organism": [term("Homo sapiens")],
        "cell_type": [term("B cell"), term("CD8-positive, alpha-beta T cell")],
        "assay": [term("10x 3' v3"), term("Smart-seq2")],
        "development_stage": [term("adult stage")],
        "sex": [term("female"), term("male")],
        "suspension_type": ["cell"],
        "explorer_url": "https://cellxgene.cziscience.com/e/d-tcell",
    },
    {
        "id": "d-goblet",
        "name": "Gut development",
        "cell_count": 3000,
        "primary_cell_count": 3000,
        "is_primary_data": "PRIMARY",
        "mean_genes_per_cell": 584.79,
        "collection_id": "c-2",
        "tissue": [term("lung")],
        "disease": [term("normal")],
        "organism": [term("Homo sapiens")],
        "cell_type": [term("intestine goblet cell"), term("myofibroblast cell")],
        "assay": [term("sci-RNA-seq3")],
        "development_stage": [term("embryonic stage")],
        "sex": [term("male")],
        "suspension_type": ["nucleus"],
        "explorer_url": None,
    },
]


class Answer:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload

    def raise_for_status(self):
        return None


@pytest.fixture
def search(monkeypatch):
    monkeypatch.setattr(cxg.requests, "get", lambda *a, **k: Answer(INDEX))

    def run(**arguments):
        tool = cxg.CellxGeneDiscoveryTool(
            {
                "name": "CxGDisc_search_datasets",
                "fields": {"endpoint": "search_datasets"},
            }
        )
        return tool.run(arguments)

    return run


def test_a_dataset_row_names_its_assay_and_its_cell_types(search):
    """Neither reached the caller, though the index serves both."""
    rows = search(tissue="lung")["data"]["datasets"]
    by_id = {row["dataset_id"]: row for row in rows}
    assert by_id["d-tcell"]["assays"] == ["10x 3' v3", "Smart-seq2"]
    assert set(by_id["d-tcell"]["cell_types"]) == {
        "B cell",
        "CD8-positive, alpha-beta T cell",
    }
    assert by_id["d-goblet"]["assays"] == ["sci-RNA-seq3"]
    assert by_id["d-tcell"]["suspension_types"] == ["cell"]
    assert by_id["d-tcell"]["sexes"] == ["female", "male"]
    assert by_id["d-tcell"]["development_stages"] == ["adult stage"]


def test_a_reused_cell_is_not_counted_as_the_study_s_own(search):
    """cell_count holds 2000 of which only 1500 are this dataset's measurement."""
    row = next(
        r
        for r in search(tissue="lung")["data"]["datasets"]
        if r["dataset_id"] == "d-tcell"
    )
    assert (row["cell_count"], row["primary_cell_count"]) == (2000, 1500)
    assert row["is_primary_data"] == "BOTH"
    assert row["mean_genes_per_cell"] == pytest.approx(1758.35)


def test_a_cell_type_search_does_not_answer_with_goblet_cells(search):
    """'goblet cell' and 'myofibroblast cell' both contain the text 't cell'."""
    answer = search(cell_type="T cell")
    assert [r["dataset_id"] for r in answer["data"]["datasets"]] == ["d-tcell"]
    assert answer["metadata"]["filters_matched_as_substring"] is None


def test_the_matching_cell_type_is_listed_first(search):
    """The list is capped, so the reason the dataset matched must survive it."""
    row = search(cell_type="T cell")["data"]["datasets"][0]
    assert row["cell_types"][0] == "CD8-positive, alpha-beta T cell"
    assert row["cell_type_count"] == 2
    assert row["cell_types_truncated"] is False


def test_a_fragment_still_matches_and_the_answer_says_it_was_loosened(search):
    """'goblet' is a whole word; 'oblet' is not, and must not silently fail."""
    whole = search(cell_type="goblet")
    assert [r["dataset_id"] for r in whole["data"]["datasets"]] == ["d-goblet"]
    assert whole["metadata"]["filters_matched_as_substring"] is None

    part = search(cell_type="oblet")
    assert [r["dataset_id"] for r in part["data"]["datasets"]] == ["d-goblet"]
    assert part["metadata"]["filters_matched_as_substring"] == ["cell_type"]
    assert "as a whole word" in part["metadata"]["filter_note"]


def test_the_new_fields_are_declared():
    """A field the schema does not name is a field a caller will not look for."""
    path = cxg.__file__.rsplit("/", 1)[0] + "/data/cellxgene_discovery_tools.json"
    config = next(
        t
        for t in json.loads(open(path).read())
        if t["name"] == "CxGDisc_search_datasets"
    )
    items = config["return_schema"]["oneOf"][0]["properties"]["datasets"]["items"]
    assert {
        "assays",
        "cell_types",
        "cell_type_count",
        "suspension_types",
        "primary_cell_count",
        "is_primary_data",
        "mean_genes_per_cell",
    } <= set(items["properties"])
