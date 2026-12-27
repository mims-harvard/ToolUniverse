"""HPA drops a column code it does not know, so a wrong code reads as "no data".

The stand-in below behaves like the service: it answers only real codes, with
HPA's own column labels. Values are the ones HPA returned on 2026-12-25.
"""

from unittest.mock import patch

import pytest

from tooluniverse.hpa_tool import (
    HPAGetComparativeExpressionTool,
    HPAGetContextualBiologicalProcessTool,
    HPAGetDiseaseExpressionTool,
    HPASearchTool,
)

TP53 = {
    "g": {"Gene": "TP53"},
    "gs": {"Gene synonym": ["LFS1", "p53"]},
    "eg": {"Ensembl": "ENSG00000141510"},
    "up": {"Uniprot": ["P04637"]},
    "upbp": {"Biological process": ["Apoptosis", "Cell cycle"]},
    "scl": {"Subcellular location": ["Nucleoplasm"]},
    "rnats": {"RNA tissue specificity": "Low tissue specificity"},
    "rnatsm": {"RNA tissue specific nTPM": None},
    "rnabcsm": {"RNA blood cell specific nTPM": None},
    "rnascsm": {"RNA single cell type specific nCPM": None},
    "t_RNA_liver": {"Tissue RNA - liver [nTPM]": "15.6"},
    "t_RNA_lung": {"Tissue RNA - lung [nTPM]": "14.3"},
    "t_RNA_thymus": {"Tissue RNA - thymus [nTPM]": "44"},
    "blood_RNA_naive_B-cell": {"Blood RNA - naive B-cell [nTPM]": "9.0"},
    "blood_RNA_memory_B-cell": {"Blood RNA - memory B-cell [nTPM]": "11.0"},
    "cell_RNA_cervical_cancer": {
        "Cell line RNA - HeLa [nTPM]": "72.3",
        "Cell line RNA - SiHa [nTPM]": "87.4",
    },
    "cell_RNA_breast_cancer": {"Cell line RNA - MCF-7 [nTPM]": "174.8"},
    "cell_RNA_lung_cancer": {
        "Cell line RNA - A-549 [nTPM]": "88.5",
        "Cell line RNA - Calu-1 [nTPM]": "0.7",
        "Cell line RNA - COR-L23 [nTPM]": "255.4",
    },
    "cell_RNA_leukemia": {"Cell line RNA - Jurkat E6.1 [nTPM]": "24.1"},
}
OTHER = {"g": {"Gene": "TP53BP1"}, "gs": {"Gene synonym": ["53BP1"]}}


class _Reply:
    status_code = 200

    def __init__(self, rows):
        self._rows = rows

    def json(self):
        return self._rows


def _hpa(url, params=None, timeout=None):
    if url.endswith(".json"):  # the gene page read by the old code

        class Page(_Reply):
            pass

        return Page({"Gene": "TP53", "RNA tissue specific nTPM": None})
    codes = params["columns"].split(",")

    def row(gene):
        out = {}
        for code in codes:
            out.update(gene.get(code, {}))
        return out

    search = params["search"]
    if search.startswith("gene_name:"):
        found = search.split(":", 1)[1].upper() in {"TP53", "P53", "LFS1"}
        return _Reply([row(TP53)] if found else [])
    # Free text: another gene that mentions the word comes first.
    return _Reply([row(OTHER), row(TP53)])


def _run(cls, **arguments):
    with patch("tooluniverse.hpa_tool.requests.get", side_effect=_hpa):
        return cls({}).run(arguments)


@pytest.mark.parametrize(
    "asked, hpa_name, value",
    [
        ("HeLa", "HeLa", "72.3"),
        ("mcf7", "MCF-7", "174.8"),
        ("A549", "A-549", "88.5"),
        ("jurkat", "Jurkat E6.1", "24.1"),
    ],
)
def test_a_cell_line_has_its_value(asked, hpa_name, value):
    data = _run(HPAGetComparativeExpressionTool, gene_name="TP53", cell_line=asked)[
        "data"
    ]
    assert data["cell_line_expression"] == value
    assert data["hpa_cell_line"] == hpa_name
    assert data["healthy_tissue_expression"] == "15.6"  # median of 14.3, 15.6, 44
    assert "3 consensus tissues" in data["healthy_tissue_basis"]
    assert data["comparison_summary"] != "Insufficient data for comparison"


def test_a_synonym_finds_the_gene_and_an_unknown_name_is_an_error():
    found = _run(HPAGetComparativeExpressionTool, gene_name="p53", cell_line="hela")
    assert found["data"]["gene_symbol"] == "TP53"
    missing = _run(HPAGetComparativeExpressionTool, gene_name="NOPE1", cell_line="hela")
    assert "no gene" in missing["error"]


def test_an_unknown_cell_line_is_an_error_not_a_missing_value():
    result = _run(HPAGetComparativeExpressionTool, gene_name="TP53", cell_line="xyz")
    assert "no cell line 'xyz'" in result["error"]


def test_a_cancer_has_its_cell_lines_and_says_they_are_cell_lines():
    data = _run(
        HPAGetDiseaseExpressionTool, gene_name="TP53", disease_name="lung cancer"
    )["data"]
    assert data["disease_expression"] == "88.5"
    assert data["healthy_expression"] == "14.3"
    assert data["cell_lines_measured"] == 3
    assert "not patient tumours" in data["disease_expression_basis"]
    assert "6.19 fold higher" in data["disease_vs_healthy"]


def test_tissue_type_chooses_the_healthy_tissue():
    arguments = {"gene_name": "TP53", "disease_name": "lung_cancer"}
    data = _run(HPAGetDiseaseExpressionTool, tissue_type="liver", **arguments)["data"]
    assert data["healthy_expression"] == "15.6"
    wrong = _run(HPAGetDiseaseExpressionTool, tissue_type="moon", **arguments)
    assert "moon" in wrong["error"]


def test_a_disease_name_that_fits_every_cancer_is_an_error():
    result = _run(HPAGetDiseaseExpressionTool, gene_name="TP53", disease_name="cancer")
    assert "more than one cancer" in result["error"]


@pytest.mark.parametrize(
    "context, value",
    [("liver", "15.6 nTPM"), ("MCF-7", "174.8 nTPM"), ("b cell", "11 nTPM")],
)
def test_a_gene_of_low_tissue_specificity_is_not_called_absent(context, value):
    data = _run(
        HPAGetContextualBiologicalProcessTool, gene_name="TP53", context_name=context
    )["data"]
    assert data["expression_in_context"] == value
    assert data["expression_level"] == "highly expressed"
    assert data["functional_relevance"] == "may be functionally relevant"


def test_a_missing_value_gives_no_verdict():
    data = _run(
        HPAGetContextualBiologicalProcessTool, gene_name="TP53", context_name="spleen"
    )["data"]
    assert data["expression_level"] == "expression level unclear"
    assert data["functional_relevance"].startswith("cannot be judged")
    assert "not expressed" not in data["contextual_conclusion"]


def test_codes_once_documented_reach_the_real_columns():
    result = _run(
        HPASearchTool,
        search_query="gene_name:TP53",
        columns="g,e,u,s,rnat,rnablm,rnascm",
    )
    assert len(result["data"][0]) == 7
    assert result["data"][0]["Ensembl"] == "ENSG00000141510"
    assert "'e' was sent as 'eg'" in result["note"]


def test_a_dropped_code_is_reported():
    result = _run(HPASearchTool, search_query="gene_name:TP53", columns="g,zzz")
    assert "1 columns for 2 codes" in result["note"]
    clean = _run(HPASearchTool, search_query="gene_name:TP53", columns="g,eg")
    assert "note" not in clean
