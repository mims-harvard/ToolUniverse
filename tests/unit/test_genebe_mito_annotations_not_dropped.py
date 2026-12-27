"""Guard: GeneBe_classify_variant must surface the mitochondrial and
splice-consensus annotation layer, not silently drop it.

GeneBe classifies chrM / chrMT variants, and this tool's own docstring names
APOGEE2 as a headline feature, yet the single-variant handler's hand-picked
field selection left out every mito-specific field (apogee2_* for mitochondrial
missense, mitotip_* for mitochondrial tRNA, and gnomad_mito_* -- the only
population frequencies a mito variant has, since gnomad_exomes/genomes_af are
null for chrM) and the dbscSNV ADA splice-consensus score. So a mitochondrial
variant came back with a germline ACMG verdict and none of the predictors that
bear on it -- a status: success that silently omitted the substance.

Field values confirmed live against api.genebe.net (2026-12):
  m.11778G>A MT-ND4 LHON  -> apogee2_score 0.926 / "Pathogenic",
                             gnomad_mito_heteroplasmic 13, homoplasmic 11
  m.3243A>G  MT-TL1 MELAS -> mitotip_score 13.35 / "Uncertain_significance"
  DPYD*2A c.1905+1G>A     -> dbscsnv_ada_score 0.99995 / "Pathogenic"

No network: the HTTP layer is mocked with those live values. Each assertion
fails on the pre-fix selection, which never requested these keys.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.genebe_tool import GeneBeTool

pytestmark = pytest.mark.unit

_CONFIG = {"name": "GeneBe_classify_variant", "type": "GeneBeTool"}


def _fake_response(json_body):
    resp = MagicMock()
    resp.status_code = 200
    resp.headers = {"content-type": "application/json"}
    resp.text = json.dumps(json_body)
    resp.json.return_value = json_body
    resp.raise_for_status.return_value = None
    return resp


# A mitochondrial missense record (m.11778G>A, LHON), trimmed to the fields the
# assertions touch, with the mito/splice fields carrying their live values.
_MITO_MISSENSE = {
    "variants": [
        {
            "chr": "M",
            "pos": 11778,
            "ref": "G",
            "alt": "A",
            "gene_symbol": "ND4",
            "acmg_classification": "Pathogenic",
            "effect": "missense_variant",
            "apogee2_score": 0.9260421991348267,
            "apogee2_prediction": "Pathogenic",
            "mitotip_score": None,
            "mitotip_prediction": None,
            "gnomad_mito_heteroplasmic": 13,
            "gnomad_mito_homoplasmic": 11,
            "gnomad_exomes_af": None,
            "gnomad_genomes_af": None,
            "dbscsnv_ada_score": None,
            "dbscsnv_ada_prediction": None,
        }
    ]
}

# A mitochondrial tRNA record (m.3243A>G, MELAS): MitoTIP, not APOGEE2.
_MITO_TRNA = {
    "variants": [
        {
            "chr": "M",
            "pos": 3243,
            "ref": "A",
            "alt": "G",
            "gene_symbol": "TRNL1",
            "acmg_classification": "Pathogenic",
            "effect": "non_coding_transcript_exon_variant",
            "apogee2_score": None,
            "apogee2_prediction": None,
            "mitotip_score": 13.348299980163574,
            "mitotip_prediction": "Uncertain_significance",
            "gnomad_mito_heteroplasmic": 6,
            "gnomad_mito_homoplasmic": 0,
        }
    ]
}

# A splice-consensus record (DPYD*2A c.1905+1G>A): dbscSNV ADA score.
_SPLICE = {
    "variants": [
        {
            "chr": "1",
            "pos": 97450058,
            "ref": "G",
            "alt": "A",
            "gene_symbol": "DPYD",
            "acmg_classification": "Likely_pathogenic",
            "effect": "splice_donor_variant",
            "dbscsnv_ada_score": 0.99994568797423,
            "dbscsnv_ada_prediction": "Pathogenic",
        }
    ]
}

# A nuclear missense record (BRAF V600E): every mito/splice field null, so the
# selection must NOT invent them -- they are simply absent, not reported wrong.
_NUCLEAR = {
    "variants": [
        {
            "chr": "7",
            "pos": 140753336,
            "ref": "A",
            "alt": "T",
            "gene_symbol": "BRAF",
            "acmg_classification": "Pathogenic",
            "effect": "missense_variant",
            "apogee2_score": None,
            "mitotip_score": None,
            "gnomad_mito_heteroplasmic": None,
            "gnomad_mito_homoplasmic": None,
            "dbscsnv_ada_score": None,
        }
    ]
}


def _run(body, args):
    tool = GeneBeTool(_CONFIG)
    with patch(
        "tooluniverse.genebe_tool.requests.get",
        return_value=_fake_response(body),
    ):
        return tool.run(args)


def test_mitochondrial_missense_surfaces_apogee2_and_mito_frequency():
    out = _run(_MITO_MISSENSE, {"chr": "M", "pos": 11778, "ref": "G", "alt": "A"})
    assert out["status"] == "success"
    d = out["data"]
    # APOGEE2 is the mito-missense pathogenicity predictor the docstring promises.
    assert d["apogee2_score"] == pytest.approx(0.9260421991348267)
    assert d["apogee2_prediction"] == "Pathogenic"
    # The only population frequencies a mito variant has.
    assert d["gnomad_mito_heteroplasmic"] == 13
    assert d["gnomad_mito_homoplasmic"] == 11


def test_mitochondrial_trna_surfaces_mitotip():
    out = _run(_MITO_TRNA, {"chr": "M", "pos": 3243, "ref": "A", "alt": "G"})
    d = out["data"]
    assert d["mitotip_score"] == pytest.approx(13.348299980163574)
    assert d["mitotip_prediction"] == "Uncertain_significance"
    assert d["gnomad_mito_heteroplasmic"] == 6
    # 0 is a real measurement (no homoplasmic carriers), not absence.
    assert d["gnomad_mito_homoplasmic"] == 0


def test_splice_consensus_surfaces_dbscsnv_ada():
    out = _run(_SPLICE, {"chr": "1", "pos": 97450058, "ref": "G", "alt": "A"})
    d = out["data"]
    assert d["dbscsnv_ada_score"] == pytest.approx(0.99994568797423)
    assert d["dbscsnv_ada_prediction"] == "Pathogenic"


def test_nuclear_variant_does_not_invent_mito_fields():
    """A nuclear variant has these fields null upstream, so they must be absent
    from the output -- added as a claim only when GeneBe actually computed one."""
    out = _run(_NUCLEAR, {"chr": "7", "pos": 140753336, "ref": "A", "alt": "T"})
    d = out["data"]
    for key in (
        "apogee2_score",
        "apogee2_prediction",
        "mitotip_score",
        "mitotip_prediction",
        "gnomad_mito_heteroplasmic",
        "gnomad_mito_homoplasmic",
        "dbscsnv_ada_score",
        "dbscsnv_ada_prediction",
    ):
        assert key not in d
    assert d["acmg_classification"] == "Pathogenic"
