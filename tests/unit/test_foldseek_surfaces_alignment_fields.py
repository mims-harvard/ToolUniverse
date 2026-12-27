"""Guard: Foldseek hits must carry the alignment the search produced.

Foldseek is a structural-alignment search: each hit the API answers carries the
aligned residue strings (``qAln``/``dbAln``), the match probability (``prob``),
the aligned lengths (``qLen``/``dbLen``), the mismatch/gap counts, the target
sequence (``tSeq``) and the organism of the hit (``taxId``/``taxName``). The
wrapper previously surfaced only target/seq_identity/e_value/score and the
start/end positions, and read a ``tDescription`` key the endpoint does not emit
(so ``target_description`` was always empty). This dropped the substance of a
structural hit -- the alignment itself, its confidence, and what organism it is.

The payload below is a real-shaped row from the live
``/result/<ticket>/0`` response (1CRN against afdb50), values as strings exactly
as the endpoint returns them. Each assertion fails against the pre-fix wrapper.
"""

import pathlib

import pytest

from tooluniverse.foldseek_tool import FoldseekTool

pytestmark = pytest.mark.unit


def _tool():
    return FoldseekTool(
        {"name": "Foldseek_search_structure", "fields": {"operation": "search"}}
    )


# One real-shaped alignment row from search.foldseek.com, strings throughout.
_ALN = {
    "query": "job_A",
    "target": "AF-P01541-F1-model_v6 Denclatoxin-B",
    "seqId": "50",
    "alnLength": "46",
    "missmatches": "23",
    "gapsopened": "0",
    "qStartPos": "1",
    "qEndPos": "46",
    "dbStartPos": "1",
    "dbEndPos": "46",
    "prob": "1",
    "eval": "2.168e-05",
    "score": "250",
    "qLen": "46",
    "dbLen": "46",
    "qAln": "TTCCPSIVARSNFNVCRLPGTPEAICATYTGCIIIPGATCPGDYAN",
    "dbAln": "KSCCPTTAARNQYNICRLPGTPRPVCAALSGCKIISGTGCPPGYRH",
    "tSeq": "KSCCPTTAARNQYNICRLPGTPRPVCAALSGCKIISGTGCPPGYRH",
    "taxId": "3965",
    "taxName": "Dendrophthora clavata",
}


def _payload():
    return {"results": [{"db": "afdb50", "alignments": [[dict(_ALN)]]}]}


def test_hit_carries_alignment_probability_and_taxonomy():
    """A structural hit must carry its alignment, confidence, and organism."""
    out = _tool()._parse_results(
        _payload(), "1CRN", "afdb50", max_results=10, ticket_id="t"
    )
    assert out["status"] == "success"
    hit = out["data"]["alignments"][0]

    # The aligned residue strings -- the alignment is the result of the search.
    assert hit["query_alignment"] == _ALN["qAln"]
    assert hit["target_alignment"] == _ALN["dbAln"]
    # Foldseek's own match probability, its confidence in the hit.
    assert hit["probability"] == 1.0
    # Aligned lengths: the denominators coverage is computed against.
    assert hit["query_length"] == 46
    assert hit["target_length"] == 46
    # Alignment quality counts.
    assert hit["mismatches"] == 23
    assert hit["gaps_opened"] == 0
    # The target's own sequence.
    assert hit["target_sequence"] == _ALN["tSeq"]
    # Which organism the structural match is in.
    assert hit["taxonomy_id"] == "3965"
    assert hit["taxonomy_name"] == "Dendrophthora clavata"
    # target_description previously read a non-existent `tDescription` key and
    # was always empty; it is derived from the target label instead.
    assert hit["target_description"] == "Denclatoxin-B"


def test_ranking_is_numeric_not_lexical():
    """e-value arrives as a string; "ranked by e-value" must still be numeric."""
    rows = [
        {**_ALN, "target": "weak", "eval": "1e-5"},
        {**_ALN, "target": "strong", "eval": "9e-99"},
    ]
    out = _tool()._parse_results(
        {"results": [{"db": "afdb50", "alignments": [rows]}]},
        "1CRN",
        "afdb50",
        max_results=10,
    )
    # Numerically 9e-99 < 1e-5, so "strong" ranks first. A lexical sort of the
    # raw strings disagrees ("1e-5" < "9e-99"), so this is sharp.
    assert [h["target"] for h in out["data"]["alignments"]] == ["strong", "weak"]


def test_source_reads_the_restored_fields():
    """Source anchors absent from the pre-fix wrapper: restoring the old
    11-field selection turns this red."""
    src = (
        pathlib.Path(__file__).resolve().parents[2]
        / "src"
        / "tooluniverse"
        / "foldseek_tool.py"
    ).read_text()
    for anchor in (
        'aln.get("prob")',
        'aln.get("qLen")',
        'aln.get("dbLen")',
        'aln.get("qAln")',
        'aln.get("dbAln")',
        'aln.get("tSeq")',
        'aln.get("taxId")',
        'aln.get("taxName")',
        'aln.get("missmatches")',
        'aln.get("gapsopened")',
    ):
        assert anchor in src, anchor
