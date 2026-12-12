"""Guard: SIGNOR wrappers must pass through the curated causal-statement fields.

SIGNOR is a curated database of causal signaling statements. Each row is a
mechanistic claim extracted from a paper, so the substance of a record is not
only the source/target/effect triple but the curated evidence and context that
make the claim usable and citable. ``_format_interaction`` previously returned
13 of the 28 TSV columns and dropped, among others, the evidence ``sentence``
(298/300 populated on TP53), the identifier namespaces needed to interpret the
entity ids across entity types, the organism, and the cell/subcellular context.
``list_pathways`` silently truncated every pathway description at 300 characters
(76 of 148 descriptions on SIGNOR's live list exceed that).

Each assertion below names a field that is the substance of what SIGNOR's own
description promises and fails against the pre-fix wrapper. The mocked payloads
are real-shaped rows from the live getData.php / getPathwayData.php responses.
"""

import pathlib

import pytest

from tooluniverse.signor_tool import SIGNORTool

pytestmark = pytest.mark.unit


class _FakeResp:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code


def _tool(operation, name):
    return SIGNORTool(
        {
            "name": name,
            "type": "SIGNORTool",
            "fields": {"operation": operation},
            "parameter": {"type": "object", "properties": {}, "required": []},
        }
    )


# One real-shaped getData.php row (28 columns, no header). databasea=UNIPROT,
# tax_id=9606, cell_data=BTO:0002181, pmid, annotator and a curated sentence.
_INTERACTION_TSV = (
    "PRKACA\tprotein\tP17612\tUNIPROT\tPTPN11\tprotein\tQ06124\tUNIPROT\t"
    "down-regulates activity\tphosphorylation\tThr73\tYGGEKFAtLAELVQY\t9606\t"
    "BTO:0002181\t\t\t\t\t\t\t\t25802336\tt\tcurator note\tmiannu\t"
    "PKA phosphorylates Shp2 on Thr73.\tSIGNOR-276891\t0.448\n"
)

# One real-shaped getPathwayData.php relations row (32 columns, header present).
# Carries regulator_location / target_location that only pathway rows have.
_PATHWAY_TSV = (
    "pathway_id\tpathway_name\tentitya\tregulator_location\ttypea\tida\t"
    "databasea\tentityb\ttarget_location\ttypeb\tidb\tdatabaseb\teffect\t"
    "mechanism\tresidue\tsequence\ttax_id\tcell_data\ttissue_data\t"
    "modulator_complex\ttarget_complex\tmodificationa\tmodaseq\t"
    "modificationb\tmodbseq\tpmid\tdirect\tannotator\tsentence\tnotes\t"
    "signor_id\tscore\n"
    "SIGNOR-AD\tAlzheimer\tAPP\tplasma membrane\tprotein\tP05067\tUNIPROT\t"
    "BACE1\tendosome\tprotein\tP56817\tUNIPROT\tup-regulates\tcleavage\t\t\t"
    "9606\tBTO:0000590\t\t\t\t\t\t\t\t12345678\tt\tcurator\t"
    "BACE1 cleaves APP in the endosome.\t\tSIGNOR-1\t0.9\n"
)

_LONG_DESC = "A" * 450  # longer than the old 300-char silent cap
_PATHWAY_LIST_TSV = (
    "sig_id\tpath_name\tpath_description\tpath_curator\n"
    f"SIGNOR-AD\tAlzheimer\t{_LONG_DESC}\tcurator\n"
)


def _run(operation, name, tsv, params, monkeypatch):
    tool = _tool(operation, name)
    monkeypatch.setattr(
        tool.session, "get", lambda *a, **k: _FakeResp(tsv)
    )
    return tool.run(params)


def test_interaction_carries_curated_evidence_and_context(monkeypatch):
    out = _run(
        "get_interactions",
        "SIGNOR_get_interactions",
        _INTERACTION_TSV,
        {"entity_id": "Q06124"},
        monkeypatch,
    )
    assert out["status"] == "success"
    row = out["data"][0]
    # The evidence sentence is the provenance of the causal claim -- SIGNOR's
    # whole value is curated mechanistic statements, and pmid alone cannot be
    # read without it.
    assert row["sentence"] == "PKA phosphorylates Shp2 on Thr73."
    # The id namespaces are needed to interpret source_id / target_id, which can
    # be UniProt, PubChem, SIGNOR complex ids, etc. depending on entity type.
    assert row["source_database"] == "UNIPROT"
    assert row["target_database"] == "UNIPROT"
    # Organism of the interaction (a param on input, but dropped from output).
    assert row["tax_id"] == "9606"
    # Biological context in which the relationship was observed.
    assert row["cell_data"] == "BTO:0002181"
    # The residue's sequence context pairs with ``residue``.
    assert row["sequence"] == "YGGEKFAtLAELVQY"
    # Curation provenance.
    assert row["notes"] == "curator note"
    assert row["annotator"] == "miannu"


def test_pathway_relation_carries_subcellular_location(monkeypatch):
    out = _run(
        "get_pathway",
        "SIGNOR_get_pathway",
        _PATHWAY_TSV,
        {"pathway_id": "SIGNOR-AD"},
        monkeypatch,
    )
    assert out["status"] == "success"
    row = out["data"][0]
    # Subcellular location of regulator and target -- mechanistic context that
    # only pathway-relation rows carry; dropping it collapses where in the cell
    # the regulation occurs.
    assert row["regulator_location"] == "plasma membrane"
    assert row["target_location"] == "endosome"
    assert row["sentence"] == "BACE1 cleaves APP in the endosome."


def test_list_pathways_returns_full_description(monkeypatch):
    out = _run(
        "list_pathways",
        "SIGNOR_list_pathways",
        _PATHWAY_LIST_TSV,
        {},
        monkeypatch,
    )
    assert out["status"] == "success"
    # The description was silently cut at 300 chars; it must now arrive whole.
    assert out["data"][0]["description"] == _LONG_DESC


def test_source_reads_the_restored_fields():
    """Source anchors: absent from the pre-fix wrapper, so restoring the old
    13-field selection (or the 300-char cut) turns this red."""
    src = (
        pathlib.Path(__file__).resolve().parents[2]
        / "src"
        / "tooluniverse"
        / "signor_tool.py"
    ).read_text()
    for anchor in (
        'row.get("sentence"',
        'row.get("databasea"',
        'row.get("databaseb"',
        'row.get("tax_id"',
        'row.get("cell_data"',
        'row.get("regulator_location"',
        'row.get("target_location"',
    ):
        assert anchor in src, anchor
    # The silent 300-char truncation must be gone.
    assert 'path_description", "")[:300]' not in src
