"""Guard: EVE_get_variant_score must carry the EVE-family scores VEP answered.

The Ensembl VEP EVE plugin returns, in the same transcript_consequence as
``eve_score``, the population-adjusted **popEVE** family (``popeve_eve``,
``popeve_score``, ``popeve_esm1v`` and the pop-adjusted variants) and the numeric
``sift_score`` / ``polyphen_score``. popEVE is the same Marks-lab model family as
EVE, so for a tool whose whole purpose is EVE pathogenicity scoring these are the
substance of the answer, not incidental annotation. The wrapper surfaced
``eve_score`` and ``eve_class`` but dropped every popEVE field and the numeric
SIFT/PolyPhen scores (while keeping their categorical predictions).

The payload is a real-shaped VEP transcript_consequence (TP53, chr17:7674220
G>A, live on rest.ensembl.org with EVE=1). Each assertion fails pre-fix.
"""

import pathlib
from unittest.mock import patch

import pytest

from tooluniverse.eve_tool import EVETool

pytestmark = pytest.mark.unit


class _FakeResp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


# One real-shaped VEP item with the EVE plugin's full field set.
_VEP = [
    {
        "transcript_consequences": [
            {
                "transcript_id": "ENST00000269305",
                "gene_symbol": "TP53",
                "amino_acids": "R/C",
                "protein_start": 248,
                "consequence_terms": ["missense_variant"],
                "impact": "MODERATE",
                "eve_score": 0.928231353761748,
                "eve_class": "Pathogenic",
                "sift_prediction": "deleterious",
                "sift_score": 0.0,
                "polyphen_prediction": "probably_damaging",
                "polyphen_score": 0.996,
                "popeve_score": -5.12,
                "popeve_eve": 0.91,
                "popeve_esm1v": -4.2,
                "popeve_pop_adjusted_eve": 0.88,
                "popeve_pop_adjusted_esm1v": -3.9,
                "popeve_gene": "TP53",
                "popeve_protein": "P04637",
                "popeve_mutant": "R248C",
                "popeve_gap_frequency": 0.02,
            }
        ]
    }
]


def _tool():
    return EVETool(
        {
            "name": "EVE_get_variant_score",
            "type": "EVETool",
            "fields": {"operation": "get_variant_score"},
        }
    )


def test_variant_score_carries_popeve_and_numeric_scores():
    """eve_score is not the only EVE-family score VEP computed for the variant."""
    with patch(
        "tooluniverse.eve_tool.requests.get",
        return_value=_FakeResp(_VEP),
    ):
        out = _tool().run({"chrom": "17", "pos": 7674220, "ref": "G", "alt": "A"})

    assert out["status"] == "success"
    row = out["data"]["eve_scores"][0]

    # popEVE: the population-adjusted EVE-family scores.
    assert row["popeve_eve"] == 0.91
    assert row["popeve_score"] == -5.12
    assert row["popeve_esm1v"] == -4.2
    assert row["popeve_pop_adjusted_eve"] == 0.88
    assert row["popeve_pop_adjusted_esm1v"] == -3.9
    assert row["popeve_mutant"] == "R248C"
    assert row["popeve_gap_frequency"] == 0.02
    # Numeric SIFT/PolyPhen scores, dropped while the categorical label was kept.
    assert row["sift_score"] == 0.0
    assert row["polyphen_score"] == 0.996
    assert row["impact"] == "MODERATE"
    # The field it already carried is still there.
    assert row["eve_score"] == 0.928231353761748


def test_source_reads_the_restored_fields():
    """Source anchors absent pre-fix: restoring the old selection turns red."""
    src = (
        pathlib.Path(__file__).resolve().parents[2]
        / "src"
        / "tooluniverse"
        / "eve_tool.py"
    ).read_text()
    for anchor in (
        'tc.get("popeve_eve")',
        'tc.get("popeve_score")',
        'tc.get("popeve_esm1v")',
        'tc.get("popeve_mutant")',
        'tc.get("sift_score")',
        'tc.get("polyphen_score")',
        'tc.get("impact")',
    ):
        assert anchor in src, anchor
