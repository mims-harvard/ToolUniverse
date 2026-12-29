"""gnomad_get_constraint dropped gnomAD's own "do not trust this value" flags.

gnomAD attaches `flags` to a constraint record to say the metrics beside them
are not reliable for that gene, and publishes them as a caveat on its own
constraint table. The query asked for eight fields and `flags` was not one of
them, so an outlier gene's metrics came back looking like any other gene's.
Confirmed live against https://gnomad.broadinstitute.org/api:

    MUC16 GRCh38   flags ['outlier_mis', 'outlier_syn']  mis_z -8.21  syn_z -4.88
    MUC16 GRCh37   flags ['mis_too_many', 'syn_outlier'] syn_z -8.41
    TTN   GRCh38   flags ['outlier_syn']                 syn_z  5.17
    BRCA1/CYP2D6/HBB/GBA1                                flags []

and the tool's answer for MUC16 was exactly:

    {"gene_symbol": "MUC16", ..., "mis_z": -8.211260320935963,
     "syn_z": -4.88343777856059, "loeuf": 0.8099446641092592}

Two more things gnomAD offers on the same node and the query never asked for:
`oe_lof_percentile` (where the LOEUF sits among all scored genes, which is how
LOEUF is used) and the transcript. gnomAD computes constraint PER TRANSCRIPT and
the answer named none at all.

HTTP is mocked, so these run offline.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.gnomad_constraint_tool import GnomADConstraintTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parent.parent.parent
    / "src/tooluniverse/data/gnomad_constraint_tools.json"
)

TOOL_CONFIG = {
    "type": "GnomADConstraintTool",
    "name": "gnomad_get_constraint",
    "parameter": {
        "type": "object",
        "properties": {
            "gene_symbol": {"type": "string"},
            "gene_id": {"type": "string"},
            "dataset": {"type": "string"},
        },
        "required": [],
    },
}

# The live GRCh38 answer for MUC16, trimmed to the fields under test.
MUC16_PAYLOAD = {
    "data": {
        "gene": {
            "symbol": "MUC16",
            "gene_id": "ENSG00000181143",
            "canonical_transcript_id": "ENST00000397910",
            "mane_select_transcript": None,
            "gnomad_constraint": {
                "flags": ["outlier_mis", "outlier_syn"],
                "pli": 2.247725481252175e-155,
                "oe_lof": 0.7581311336976987,
                "oe_lof_lower": 0.7101227310072917,
                "oe_lof_upper": 0.8099446641092592,
                "oe_lof_percentile": 40,
                "mis_z": -8.211260320935963,
                "syn_z": -4.88343777856059,
                "lof_z": 5.891316339646543,
                "exp_lof": 824.3956384585254,
                "obs_lof": 625,
            },
        }
    }
}

BRCA1_PAYLOAD = {
    "data": {
        "gene": {
            "symbol": "BRCA1",
            "gene_id": "ENSG00000012048",
            "canonical_transcript_id": "ENST00000357654",
            "mane_select_transcript": {
                "ensembl_id": "ENST00000357654",
                "ensembl_version": "9",
                "refseq_id": "NM_007294",
                "refseq_version": "4",
            },
            "gnomad_constraint": {
                "flags": [],
                "pli": 5.517117679826177e-38,
                "oe_lof_upper": 0.927589724465447,
                "oe_lof_percentile": 51,
                "mis_z": 1.73357180717296,
                "syn_z": 2.040732980468743,
            },
        }
    }
}


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _run(monkeypatch, payload, arguments):
    """Run the tool with its single HTTP POST replaced, capturing the request."""
    sent = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        sent["url"] = url
        sent["body"] = json
        return _FakeResponse(payload)

    monkeypatch.setattr("tooluniverse.gnomad_constraint_tool.requests.post", fake_post)
    result = GnomADConstraintTool(TOOL_CONFIG).run(arguments)
    return result, sent


def test_query_asks_gnomad_for_the_constraint_flags(monkeypatch):
    """The selection set must request `flags` at all.

    On origin/main the string "flags" does not occur anywhere in
    gnomad_constraint_tool.py, so gnomAD was never asked for it and no amount of
    response parsing could recover it.
    """
    _, sent = _run(monkeypatch, BRCA1_PAYLOAD, {"gene_symbol": "BRCA1"})
    query = sent["body"]["query"]
    assert "flags" in query
    assert "oe_lof_percentile" in query
    assert "canonical_transcript_id" in query
    assert "mane_select_transcript" in query


def test_flagged_gene_says_gnomad_does_not_trust_these_metrics(monkeypatch):
    """MUC16's answer must carry gnomAD's caveat, in the list and in prose."""
    result, _ = _run(monkeypatch, MUC16_PAYLOAD, {"gene_symbol": "MUC16"})
    assert result["status"] == "success"
    data = result["data"]

    assert data["flags"] == ["outlier_mis", "outlier_syn"]

    # A list a caller may not read is not a disclosure: the flags decide whether
    # the numbers beside them mean anything, so an unmissable sentence goes with
    # them. On main there is no such key and no flags list either.
    warning = data["constraint_warning"]
    assert "outlier_mis" in warning
    assert "outlier_syn" in warning
    assert "not consider them reliable" in warning

    # The metrics themselves are unchanged -- the repair discloses, it does not
    # suppress or recompute.
    assert data["mis_z"] == pytest.approx(-8.211260320935963)
    assert data["syn_z"] == pytest.approx(-4.88343777856059)
    assert data["loeuf"] == pytest.approx(0.8099446641092592)


def test_unflagged_gene_carries_an_empty_flag_list_and_no_warning(monkeypatch):
    """BRCA1 is not flagged, so it must not acquire a warning."""
    result, _ = _run(monkeypatch, BRCA1_PAYLOAD, {"gene_symbol": "BRCA1"})
    data = result["data"]
    assert data["flags"] == []
    assert "constraint_warning" not in data


def test_answer_names_the_transcript_the_constraint_was_computed_on(monkeypatch):
    """gnomAD scores constraint per transcript; the answer named no transcript."""
    result, _ = _run(monkeypatch, BRCA1_PAYLOAD, {"gene_symbol": "BRCA1"})
    data = result["data"]
    assert data["canonical_transcript_id"] == "ENST00000357654"
    assert data["mane_select_transcript_id"] == "ENST00000357654"
    assert data["mane_select_refseq_id"] == "NM_007294.4"
    # The percentile is how LOEUF is normally used and is not derivable from the
    # value alone.
    assert data["oe_lof_percentile"] == 51


def test_grch37_still_selects_the_v2_constraint_table(monkeypatch):
    """The dataset-to-assembly switch worked and must keep working."""
    _, sent = _run(
        monkeypatch, BRCA1_PAYLOAD, {"gene_symbol": "TTN", "dataset": "gnomad_r2_1"}
    )
    assert sent["body"]["variables"]["referenceGenome"] == "GRCh37"

    _, sent38 = _run(monkeypatch, BRCA1_PAYLOAD, {"gene_symbol": "TTN"})
    assert sent38["body"]["variables"]["referenceGenome"] == "GRCh38"


def test_config_documents_the_flags_and_the_transcript():
    """The declared schema and description must match what is now returned."""
    configs = json.loads(CONFIG_PATH.read_text())
    config = next(c for c in configs if c["name"] == "gnomad_get_constraint")

    assert "flags" in config["description"]
    assert "PER TRANSCRIPT" in config["description"]

    branch = next(
        b
        for b in config["return_schema"]["oneOf"]
        if "loeuf" in (b.get("properties") or {})
    )
    properties = branch["properties"]
    for key in (
        "flags",
        "constraint_warning",
        "oe_lof_percentile",
        "canonical_transcript_id",
        "mane_select_transcript_id",
    ):
        assert key in properties, key
