"""Unit tests for FinnGen_phewas_by_variant (FinnGenTool endpoint_type=phewas_by_variant).

Network is fully mocked so these run in CI. They cover the logic the live API
cannot exercise deterministically:
  - rsID -> GRCh38 candidate resolution via Ensembl, multi-allelic (try each alt)
  - selecting the candidate actually present in FinnGen (absent ones answer 404)
  - p-value sorting, max_pval filtering, and offset/limit pagination
  - input validation and the error envelope
  - absent variant -> success with an empty association list and a note
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.finngen_tool import (
    FinnGenTool,
    _fg_canon_variant,
    _fg_resolve_rsid,
)

pytestmark = pytest.mark.unit


def _cfg():
    return {
        "name": "FinnGen_phewas_by_variant",
        "type": "FinnGenTool",
        "fields": {"endpoint_type": "phewas_by_variant"},
        "parameter": {"type": "object", "properties": {}},
        "timeout": 5,
    }


def _resp(status=200, json_body=None):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = json_body
    r.raise_for_status.return_value = None
    return r


_ENSEMBL_RS7903146 = {
    "name": "rs7903146",
    "synonyms": ["rs60693287"],
    "most_severe_consequence": "intron_variant",
    "var_class": "SNP",
    "mappings": [
        {
            "assembly_name": "GRCh38",
            "seq_region_name": "10",
            "start": 112998590,
            "allele_string": "C/G/T",
        },
        # A GRCh37 mapping must be ignored.
        {
            "assembly_name": "GRCh37",
            "seq_region_name": "10",
            "start": 114758349,
            "allele_string": "C/T",
        },
    ],
}

_FINNGEN_VARIANT = {
    "variant": {
        "varid": "10:112998590:C:T",
        "chr": 10,
        "pos": 112998590,
        "ref": "C",
        "alt": "T",
        "annotation": {"rsids": "rs7903146"},
    },
    "regions": [{"phenocode": "T2D", "chr": 10, "start": 1, "end": 2, "type": "finemap"}],
    "results": [
        {
            "phenocode": "T2D",
            "phenostring": "Type 2 diabetes",
            "category": "Diabetes endpoints",
            "pval": 1e-282,
            "mlogp": 281.9,
            "beta": 0.256,
            "sebeta": 0.007,
            "maf": 0.199,
            "maf_case": 0.230,
            "maf_control": 0.192,
            "n_case": 82878,
            "n_control": 403489,
            "n_sample": 486367,
        },
        {
            "phenocode": "RX_STATIN",
            "phenostring": "Statin medication",
            "category": "Circulatory",
            "pval": 6e-20,
            "mlogp": 19.2,
            "beta": 0.056,
            "n_case": 183578,
            "n_control": 316770,
        },
        {
            "phenocode": "AB1_X",
            "phenostring": "Some infection",
            "category": "Infections",
            "pval": 0.3,  # above GWS, sorts last
            "beta": 0.01,
        },
        # A malformed row (no phenocode) must be dropped silently.
        {"pval": 1e-99},
    ],
}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def test_canon_variant_formats():
    assert _fg_canon_variant("10:112998590:C:T") == "10:112998590:C:T"
    assert _fg_canon_variant("chr10-112998590-c-t") == "10:112998590:C:T"
    assert _fg_canon_variant("garbage") is None


def test_resolve_rsid_multiallelic_grch38_only():
    with patch("tooluniverse.finngen_tool.requests.get") as g:
        g.return_value = _resp(200, _ENSEMBL_RS7903146)
        cands, err, record = _fg_resolve_rsid("rs7903146", 5)
    assert err is None
    # Two alts on GRCh38 (G and T); the GRCh37 mapping is ignored.
    assert cands == ["10:112998590:C:G", "10:112998590:C:T"]
    assert record["rsid"] == "rs7903146"


# --------------------------------------------------------------------------- #
# Input validation
# --------------------------------------------------------------------------- #
def test_missing_input_returns_error():
    out = FinnGenTool(_cfg()).run({})
    assert out["status"] == "error"
    assert "rsid" in out["error"].lower()


def test_bad_variant_returns_error():
    out = FinnGenTool(_cfg()).run({"variant": "garbage"})
    assert out["status"] == "error"
    assert "Invalid variant" in out["error"]


def test_bad_rsid_returns_error():
    out = FinnGenTool(_cfg()).run({"rsid": "notanrsid"})
    assert out["status"] == "error"
    assert "Invalid rsID" in out["error"]


# --------------------------------------------------------------------------- #
# Core behaviour
# --------------------------------------------------------------------------- #
def test_explicit_variant_sorts_and_paginates():
    with patch("tooluniverse.finngen_tool.requests.get") as g:
        g.return_value = _resp(200, _FINNGEN_VARIANT)
        out = FinnGenTool(_cfg()).run({"variant": "10:112998590:C:T", "limit": 2})
    assert out["status"] == "success"
    assocs = out["data"]["associations"]
    # 3 valid rows (malformed one dropped); sorted ascending by p-value, page of 2.
    assert [a["phenocode"] for a in assocs] == ["T2D", "RX_STATIN"]
    assert out["metadata"]["total_associations"] == 3
    assert out["metadata"]["has_more"] is True
    assert out["metadata"]["next_offset"] == 2
    assert out["data"]["rsids"] == "rs7903146"


def test_max_pval_filter():
    """max_pval drops associations above the threshold before pagination."""
    with patch("tooluniverse.finngen_tool.requests.get") as g:
        g.return_value = _resp(200, _FINNGEN_VARIANT)
        out = FinnGenTool(_cfg()).run({"variant": "10:112998590:C:T", "max_pval": 5e-8})
    codes = [a["phenocode"] for a in out["data"]["associations"]]
    assert codes == ["T2D", "RX_STATIN"]  # AB1_X (p=0.3) excluded
    assert out["metadata"]["total_associations"] == 2


def test_rsid_tries_each_candidate_and_picks_present_one():
    """First alt (C:G) is absent (404); second (C:T) is present and selected."""

    def side_effect(url, **kwargs):
        if "rest.ensembl.org" in url:
            return _resp(200, _ENSEMBL_RS7903146)
        if url.endswith("10:112998590:C:G"):
            return _resp(404, None)
        if url.endswith("10:112998590:C:T"):
            return _resp(200, _FINNGEN_VARIANT)
        raise AssertionError(f"unexpected url {url}")

    with patch("tooluniverse.finngen_tool.requests.get", side_effect=side_effect):
        out = FinnGenTool(_cfg()).run({"rsid": "rs7903146", "limit": 1})
    assert out["status"] == "success"
    assert out["data"]["variant"] == "10:112998590:C:T"
    assert out["data"]["associations"][0]["phenocode"] == "T2D"
    assert out["metadata"]["resolved_variant"]["rsid"] == "rs7903146"


def test_absent_variant_returns_empty_success():
    """A variant absent from FinnGen (HTTP 404) yields success with no associations."""
    with patch("tooluniverse.finngen_tool.requests.get") as g:
        g.return_value = _resp(404, None)
        out = FinnGenTool(_cfg()).run({"variant": "1:999999999:C:T"})
    assert out["status"] == "success"
    assert out["data"]["associations"] == []
    assert out["metadata"]["total_associations"] == 0
    assert "not present" in out["metadata"]["note"]
