"""Three HPA tools answered with whichever gene HPA's free-text search listed first.

``search_download.php`` without a field prefix is a free-text search: it returns
every gene whose record mentions the word, in HPA's own order. Reading row 0 of
that answer and reporting it under the name the caller asked for gave, live on
2026-12-27:

    HPA_get_rna_expression_by_source  insulin / pancreas -> 60.3 nTPM
        -- that is INSR, the insulin RECEPTOR. INS itself is 12,197.1.
    HPA_get_rna_expression_by_source  TP5 / liver        -> 412.8 nTPM (ATP5F1A)
    HPA_get_subcellular_location      insulin            -> INSR's locations
    HPA_get_biological_processes_by_gene  insulin        -> INSR's processes

and a gene HPA does not hold at all was a SUCCESS carrying expression_value
"N/A" with an inner status "Gene not found", which reads as "not expressed".

``find_gene_row`` in the same module already asks the restricted question
(``gene_name:`` matches the symbol and its synonyms; an Ensembl id is searched
as itself) and refuses to answer with another gene. All three tools now use it.
Offline: HPA's answers are mocked, with only the columns that were asked for, as
HPA does. A mock that returns whole rows hid that Ensembl ids had stopped
working: the ``eg`` column they are recognised by was never requested.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

import tooluniverse
from tooluniverse.hpa_tool import (
    HPAGetBiologicalProcessTool,
    HPAGetRnaExpressionBySourceTool,
    HPAGetSubcellularLocationTool,
)

pytestmark = pytest.mark.unit

CONFIGS = json.loads(
    (Path(tooluniverse.__file__).parent / "data" / "hpa_tools.json").read_text("utf-8")
)

# Live rows for ?search=insulin, in HPA's order: the receptor first, the
# hormone third.
INSULIN_ROWS = [
    {
        "Gene": "INSR",
        "Ensembl": "ENSG00000171105",
        "Gene synonym": ["CD220"],
        "Tissue RNA - pancreas [nTPM]": "60.3",
        "Subcellular main location": ["Plasma membrane"],
        "Biological process": ["Carbohydrate metabolism"],
    },
    {"Gene": "IGF1R", "Gene synonym": ["CD221"]},
    {
        "Gene": "INS",
        "Gene synonym": ["IDDM1"],
        "Tissue RNA - pancreas [nTPM]": "12197.1",
    },
]
ERBB2_ROW = {
    "Gene": "ERBB2",
    "Ensembl": "ENSG00000141736",
    "Gene synonym": ["HER2", "NEU"],
    "Tissue RNA - liver [nTPM]": "30.7",
    "Subcellular main location": ["Plasma membrane"],
    "Biological process": ["Host-virus interaction"],
}


COLUMN_LABELS = {
    "g": "Gene",
    "gs": "Gene synonym",
    "eg": "Ensembl",
    "scml": "Subcellular main location",
    "scal": "Subcellular additional location",
    "upbp": "Biological process",
    "t_RNA_liver": "Tissue RNA - liver [nTPM]",
    "t_RNA_pancreas": "Tissue RNA - pancreas [nTPM]",
}


def _hpa(rows, by_name=None):
    """Mock HPA: only the columns asked for, and `gene_name:` as its own search.

    `rows` answers a free-text search, `by_name` (default: the same rows) one
    restricted to symbols and synonyms.
    """
    searches = []

    def answer(search_term, columns, format_type="json"):
        searches.append((search_term, columns))
        labels = {COLUMN_LABELS.get(c) for c in columns.split(",")}
        restricted = search_term.startswith("gene_name:") and by_name is not None
        found = by_name if restricted else rows
        return [{k: v for k, v in row.items() if k in labels} for row in found]

    return answer, searches


def _tool(cls, name):
    config = next(c for c in CONFIGS if c["name"] == name)
    return cls(config)


TOOLS = [
    (
        HPAGetRnaExpressionBySourceTool,
        "HPA_get_rna_expression_by_source",
        {"source_type": "tissue", "source_name": "pancreas"},
    ),
    (HPAGetSubcellularLocationTool, "HPA_get_subcellular_location", {}),
    (HPAGetBiologicalProcessTool, "HPA_get_biological_processes_by_gene", {}),
]


@pytest.mark.parametrize("cls, name, extra", TOOLS)
def test_another_gene_is_never_passed_off_as_the_one_asked_for(cls, name, extra):
    answer, searches = _hpa(INSULIN_ROWS, by_name=[])
    tool = _tool(cls, name)

    with patch.object(tool, "_make_api_request", side_effect=answer):
        result = tool.run({"gene_name": "insulin", **extra})

    assert result["status"] == "error", result
    assert "insulin" in result["error"]
    # Named as candidates only: none of their values, and none asked for.
    assert result["candidate_genes"] == ["INSR", "IGF1R", "INS"]
    assert "INSR, IGF1R, INS" in result["error"]
    text = json.dumps(result)
    for value in ("60.3", "12197.1", "Plasma membrane", "Carbohydrate"):
        assert value not in text
    assert searches[0][0] == "gene_name:insulin"
    free_text = [columns for term, columns in searches if term == "insulin"]
    assert free_text == ["g,gs,eg"], searches


@pytest.mark.parametrize("gene", ["ENSG00000141736", "ensg00000141736.18"])
@pytest.mark.parametrize("cls, name, extra", TOOLS)
def test_an_ensembl_id_finds_its_gene(cls, name, extra, gene):
    answer, searches = _hpa([ERBB2_ROW], by_name=[])
    tool = _tool(cls, name)

    with patch.object(tool, "_make_api_request", side_effect=answer):
        result = tool.run({"gene_name": gene, **{**extra, "source_name": "liver"}})

    assert result["status"] == "success", result
    assert searches[0][0] == "ENSG00000141736"
    assert "ERBB2" in json.dumps(result["data"]) or "30.7" in json.dumps(result["data"])
    # The column added to recognise the gene stays out of the answer.
    assert "Ensembl" not in result["data"]


@pytest.mark.parametrize("cls, name, extra", TOOLS)
def test_an_unknown_ensembl_id_is_an_error(cls, name, extra):
    answer, _ = _hpa([])
    tool = _tool(cls, name)

    with patch.object(tool, "_make_api_request", side_effect=answer):
        result = tool.run({"gene_name": "ENSG00000999999", **extra})

    assert result["status"] == "error", result
    assert "ENSG00000999999" in result["error"]


@pytest.mark.parametrize("cls, name, extra", TOOLS)
def test_a_gene_hpa_does_not_hold_is_an_error_not_an_empty_success(cls, name, extra):
    answer, _ = _hpa([])
    tool = _tool(cls, name)

    with patch.object(tool, "_make_api_request", side_effect=answer):
        result = tool.run({"gene_name": "FAKEGENE123", **extra})

    assert result["status"] == "error", result
    # Said once: no copy of the whole error under `data`.
    assert json.dumps(result).count("FAKEGENE123") == 1, result
    assert "Gene not found" not in json.dumps(result)


@pytest.mark.parametrize("cls, name, extra", TOOLS)
def test_a_synonym_still_resolves_to_its_gene(cls, name, extra):
    """The restriction must not cost HER2 -> ERBB2."""
    answer, _ = _hpa([ERBB2_ROW])
    tool = _tool(cls, name)

    with patch.object(tool, "_make_api_request", side_effect=answer):
        result = tool.run({"gene_name": "HER2", **{**extra, "source_name": "liver"}})

    assert result["status"] == "success", result
    # Either the resolved symbol or the value that only ERBB2's row carries.
    assert "ERBB2" in json.dumps(result["data"]) or "30.7" in json.dumps(result["data"])


def test_a_known_gene_with_no_value_for_the_source_is_still_a_success():
    """The distinction the error must not swallow: held gene, no number."""
    answer, _ = _hpa([{"Gene": "INS", "Gene synonym": ["IDDM1"]}])
    tool = _tool(HPAGetRnaExpressionBySourceTool, "HPA_get_rna_expression_by_source")

    with patch.object(tool, "_make_api_request", side_effect=answer):
        result = tool.run(
            {"gene_name": "INS", "source_type": "tissue", "source_name": "pancreas"}
        )

    assert result["status"] == "success", result
    assert result["data"]["expression_value"] == "N/A"
    assert result["data"]["status"] == "no_expression_data_for_source"
    assert "published no number" in result["data"]["note"]


def test_the_optional_filter_is_not_required():
    """Every call without `filter_processes` failed validation before this."""
    config = next(
        c for c in CONFIGS if c["name"] == "HPA_get_biological_processes_by_gene"
    )

    assert config["parameter"]["required"] == ["gene_name"]
    assert config["parameter"]["properties"]["filter_processes"]["default"] is True
