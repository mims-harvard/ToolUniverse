"""CellMarker must surface the provenance, ontology and gene cross-references
it curates per marker record.

CellMarker 3.0's marker table carries 23 columns per record. The 2.0-era
handler loaded only eight and returned a record of
``{species, tissue_class, tissue_type, cell_type, cell_name, cell_marker,
source, supports}`` -- dropping, without disclosing it, the publication behind
each marker-cell assignment (``pmid``/``title``/``journal``/``year``), the Cell
Ontology and UBERON identifiers that cross-reference the cell type and tissue
(``cellontology_id``/``uberon_id``), and the NCBI/UniProt identifiers and name
of the marker gene (``gene_id``/``uniprot_id``/``gene_name``/``gene_type``),
plus the assay that reported it (``technology_seq``). For a database whose whole
value is literature-curated markers, the citation is the substance of the
record, so every one of these must reach the caller.

Each case names the field and why it is the substance of the answer. All of
them fail against the pre-fix ``_records`` (which built an eight-key dict).
"""

import pytest

from helpers.cellmarker import publish
from tooluniverse.cellmarker_tool import CellMarkerTool

pytestmark = pytest.mark.unit


@pytest.fixture
def record(monkeypatch, tmp_path):
    """One fully-populated record, found by its gene."""
    publish(monkeypatch, tmp_path, [{}])
    tool = CellMarkerTool({"name": "cellmarker_search_by_gene"})
    result = tool.run({"operation": "search_by_gene", "gene_symbol": "CD19"})
    return result["data"]["records"][0]


# field -> (value in the row, why it is the substance of the record)
MEASURED = {
    # Provenance: CellMarker is curated from tens of thousands of publications;
    # without the PMID a caller cannot cite which study backs the assignment.
    "pmid": ("40670619", "publication that curated this marker-cell assignment"),
    "title": ("Localized marker detector", "title of the source publication"),
    "journal": ("communications biology", "journal of the source publication"),
    "year": ("2025", "year of the source publication"),
    # Ontology join keys: cross-reference the cell type and tissue.
    "cell_ontology_id": ("CL_0000236", "Cell Ontology id for the cell type"),
    "uberon_id": ("UBERON_0002481", "UBERON anatomy id for the tissue"),
    # Marker-gene identifiers: resolve the symbol to NCBI/UniProt.
    "gene_id": ("930", "NCBI Gene id of the marker gene"),
    "uniprot_id": ("P15391", "UniProt accession of the marker gene"),
    "gene_name": ("CD19 molecule", "full name of the marker gene"),
    "gene_type": ("protein_coding", "biotype of the marker gene"),
    # The assay that reported the marker.
    "technology": ("scRNA-seq", "experimental technology that reported the marker"),
}


@pytest.mark.parametrize(("field", "spec"), sorted(MEASURED.items()))
def test_record_carries_field(record, field, spec):
    value, reason = spec
    assert field in record, f"{field} dropped ({reason})"
    assert record[field] == value, f"{field} wrong ({reason})"


def test_original_fields_are_still_present(record):
    """Widening must not drop what the record already carried."""
    for field in ("cell_marker", "cell_name", "tissue_type", "supports"):
        assert field in record
    assert record["supports"] == 1
