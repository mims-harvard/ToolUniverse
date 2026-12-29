"""HPA_get_gene_tsv_data_by_ensembl_id asked for two columns HPA does not have.

``HPAGetGeneXMLTool`` requested
``columns=g,gs,up,upbp,rnatsm,cell_RNA_a549,cell_RNA_hela``. The catalogue at
the top of ``hpa_tool.py`` records that HPA has no per-cell-line download
column (``cell_RNA_<cancer type>`` is the only form) and that
``search_download.php`` drops a code it does not recognise *without an error*.
So both cell-line codes were dropped from every request ever sent, and the
tool returned a five-column TSV where seven columns were asked for, with
nothing saying two were missing.

Measured live on 2026-12-29 for ENSG00000141510 (TP53):

    columns=g,gs,up,upbp,rnatsm,cell_RNA_a549,cell_RNA_hela
      -> Gene, Gene synonym, Uniprot, Biological process,
         RNA tissue specific nTPM           (no cell-line column at all)

    columns=...,cell_RNA_lung_cancer,cell_RNA_cervical_cancer
      -> ... "Cell line RNA - A-549 [nTPM]" = 88.5
         ... "Cell line RNA - HeLa [nTPM]"  = 72.3

No network: the HPA response is faked and the request is asserted on.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.hpa_tool import HPAGetGeneXMLTool

pytestmark = pytest.mark.unit


# What HPA answers when the two group columns are asked for: the group expands
# to every cell line of that cancer type, so the real header is long.
GROUP_TSV = (
    "Gene\tGene synonym\tUniprot\tBiological process\tRNA tissue specific nTPM\t"
    "Cell line RNA - C-33 A [nTPM]\tCell line RNA - HeLa [nTPM]\t"
    "Cell line RNA - SiHa [nTPM]\tCell line RNA - A-427 [nTPM]\t"
    "Cell line RNA - A-549 [nTPM]\n"
    "TP53\tLFS1, p53\tP04637\tApoptosis\t\t79.7\t72.3\t87.4\t24.9\t88.5\n"
)


def _tool():
    return HPAGetGeneXMLTool(
        {
            "name": "HPA_get_gene_tsv_data_by_ensembl_id",
            "fields": {"endpoint": "x", "timeout": 30, "format": "tsv"},
            "parameter": {"properties": {}, "required": ["ensembl_id"]},
        }
    )


@pytest.fixture
def hpa(monkeypatch):
    """Record the columns asked for; answer with the group table."""
    asked = {}

    def fake_request(self, search_term, columns, format_type="json"):
        asked["search"] = search_term
        asked["columns"] = columns.split(",")
        asked["format"] = format_type
        return {"tsv_data": GROUP_TSV}

    monkeypatch.setattr(
        "tooluniverse.hpa_tool.HPASearchApiTool._make_api_request", fake_request
    )
    return asked


def test_the_request_uses_column_codes_hpa_serves(hpa):
    _tool().run({"ensembl_id": "ENSG00000141510"})

    # On origin/main these two are what was sent, and HPA drops both.
    assert "cell_RNA_a549" not in hpa["columns"]
    assert "cell_RNA_hela" not in hpa["columns"]
    # The groups A-549 and HeLa actually belong to.
    assert "cell_RNA_lung_cancer" in hpa["columns"]
    assert "cell_RNA_cervical_cancer" in hpa["columns"]


def test_the_two_named_cell_lines_come_back_with_their_values(hpa):
    result = _tool().run({"ensembl_id": "ENSG00000141510"})

    assert "Cell line RNA - A-549 [nTPM]" in result["columns"]
    assert "Cell line RNA - HeLa [nTPM]" in result["columns"]
    header, row = result["tsv_data"].splitlines()[:2]
    values = dict(zip(header.split("\t"), row.split("\t")))
    assert values["Cell line RNA - A-549 [nTPM]"] == "88.5"
    assert values["Cell line RNA - HeLa [nTPM]"] == "72.3"
    assert result["columns_not_served"] == []
    assert "nTPM" in result["expression_unit"]


def test_the_other_cell_lines_of_the_group_are_not_passed_on(hpa):
    """The lung group alone is over 200 columns; only the two named stay."""
    result = _tool().run({"ensembl_id": "ENSG00000141510"})

    cell_line_columns = [c for c in result["columns"] if c.startswith("Cell line RNA")]
    assert cell_line_columns == [
        "Cell line RNA - HeLa [nTPM]",
        "Cell line RNA - A-549 [nTPM]",
    ]
    assert "C-33 A" not in result["tsv_data"]


def test_a_column_hpa_does_not_serve_is_named_rather_than_left_blank(monkeypatch):
    """HPA dropping a column must not read as the cell line having no value."""

    def fake_request(self, search_term, columns, format_type="json"):
        return {
            "tsv_data": (
                "Gene\tCell line RNA - HeLa [nTPM]\n"  # A-549 absent
                "TP53\t72.3\n"
            )
        }

    monkeypatch.setattr(
        "tooluniverse.hpa_tool.HPASearchApiTool._make_api_request", fake_request
    )

    result = _tool().run({"ensembl_id": "ENSG00000141510"})

    assert result["columns_not_served"] == ["Cell line RNA - A-549 [nTPM]"]
