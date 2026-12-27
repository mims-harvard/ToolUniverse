"""RegulomeDB evidence-graph summarisation.

The regulatory annotations RegulomeDB is queried for live in its evidence
graph (``@graph``): eQTLs name the GENE whose expression the variant affects,
ChIP-seq the TF bound here, Histone ChIP-seq the mark, chromatin-state the
state, DNase/ATAC the open-chromatin biosamples. The wrapper used to return
only ``total_supporting_datasets`` (a bare count of those rows) and the boolean
``features`` flags, so a caller was told ``QTL: true`` without ever learning
which gene, and ``ChIP: true`` without ever learning which factor.

These tests drive ``_summarize_evidence`` directly with a fixture shaped like
the live ``@graph`` (the real rs4994 shape: eQTLs -> GOT1L1/RAB11FIP1, ChIP-seq
-> BACH1 et al.), so they assert the grouping rule without needing the network.
"""

import json
from pathlib import Path

from tooluniverse.regulomedb_tool import RegulomeDBRESTTool


def _row(method, *, target=None, value=None, biosample=None):
    return {
        "method": method,
        "target_label": target,
        "value": value,
        "biosample_ontology": {"term_name": biosample} if biosample else None,
    }


# Shape of the real rs4994 @graph: 4 eQTL rows naming two regulated genes,
# ChIP-seq rows naming bound TFs, plus accessibility/state rows with no label.
RS4994 = (
    [
        _row("eQTLs", value="RAB11FIP1", biosample="esophagus muscularis mucosa"),
        _row("eQTLs", value="RAB11FIP1", biosample="pancreas"),
        _row("eQTLs", value="GOT1L1", biosample="thyroid gland"),
        _row("eQTLs", value="GOT1L1", biosample="esophagus muscularis mucosa"),
    ]
    + [_row("ChIP-seq", target="BACH1", value="39.9", biosample="H1")]
    + [_row("ChIP-seq", target="EZH2", value="12.1", biosample="H1")]
    + [_row("Histone ChIP-seq", target="H3K4me3", biosample="H1")]
    + [_row("DNase-seq", value="0.83", biosample="pancreas") for _ in range(17)]
    + [_row("chromatin state", value="EnhBiv", biosample="neurosphere")]
)


def test_eqtl_rows_surface_the_regulated_gene():
    """The gene an eQTL regulates is in `value`, and it must reach the caller."""
    out = RegulomeDBRESTTool._summarize_evidence(RS4994)
    assert out["eqtl_target_genes"] == ["GOT1L1", "RAB11FIP1"]
    eqtl = next(e for e in out["evidence_summary"] if e["method"] == "eQTLs")
    assert eqtl["label_type"] == "regulated_gene"
    assert eqtl["labels"] == ["GOT1L1", "RAB11FIP1"]
    assert eqtl["n_records"] == 4


def test_chip_seq_rows_surface_the_bound_factor():
    """ChIP-seq names the TF in `target_label`; a bare `ChIP: true` could not."""
    out = RegulomeDBRESTTool._summarize_evidence(RS4994)
    chip = next(e for e in out["evidence_summary"] if e["method"] == "ChIP-seq")
    assert chip["label_type"] == "bound_factor"
    assert chip["labels"] == ["BACH1", "EZH2"]


def test_every_method_is_a_group_sorted_by_record_count():
    out = RegulomeDBRESTTool._summarize_evidence(RS4994)
    methods = [e["method"] for e in out["evidence_summary"]]
    # eQTLs (4) ties DNase-seq (17 rows) -> DNase first, then eQTLs after chip(2).
    assert methods[0] == "DNase-seq"
    assert set(methods) == {
        "eQTLs",
        "ChIP-seq",
        "Histone ChIP-seq",
        "DNase-seq",
        "chromatin state",
    }
    dnase = next(e for e in out["evidence_summary"] if e["method"] == "DNase-seq")
    assert dnase["label_type"] == "chromatin_accessibility"
    assert dnase["labels"] == []
    assert dnase["n_biosamples"] == 1


def test_labels_are_capped_with_a_flag():
    rows = [_row("ChIP-seq", target=f"TF{i}") for i in range(250)]
    out = RegulomeDBRESTTool._summarize_evidence(rows)
    chip = out["evidence_summary"][0]
    assert chip["n_labels"] == 250
    assert len(chip["labels"]) == RegulomeDBRESTTool.EVIDENCE_LABEL_CAP
    assert chip["labels_truncated"] is True


def test_empty_and_missing_graph_are_safe():
    for graph in ([], None):
        out = RegulomeDBRESTTool._summarize_evidence(graph)
        assert out["evidence_summary"] == []
        assert out["eqtl_target_genes"] == []


def test_schema_declares_the_evidence_fields():
    """The contract the agent reads must name the new fields."""
    data = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"
    cfg = json.loads((data / "regulomedb_tools.json").read_text(encoding="utf-8"))[0]
    success = cfg["return_schema"]["oneOf"][0]
    props = success["properties"]
    for name in ("evidence_summary", "eqtl_target_genes", "evidence_note"):
        assert name in props, f"{name} is returned and not declared"
    item = props["evidence_summary"]["items"]["properties"]
    for name in ("method", "label_type", "n_records", "labels", "biosamples"):
        assert name in item, f"evidence_summary items must declare {name}"
