"""Regression guard for OpenCRAVAT_annotate_variant dropping the per-transcript
mappings (and coding/exon) the API answered.

WHY: the OpenCRAVAT `crx` block reports the variant's consequence on ONE
transcript, but also carries `all_mappings` -- the same variant's effect on
every transcript it maps to -- plus `coding` and `exonno`. The protein
numbering differs between isoforms: BRAF chr7:140753336 A>T (confirmed live) is

    crx.achange              -> p.Val600Glu  (one transcript)
    crx.all_mappings["BRAF"] -> p.Val600Glu AND p.Val640Glu

The old wrapper surfaced only crx's single line and discarded `all_mappings`,
`coding` and `exonno`, so a caller reading "p.Val600Glu" had no way to know the
variant is numbered p.Val640Glu on another isoform.

The fix parses `all_mappings` into structured per-transcript rows and surfaces
`coding` / `exon_number`. Removing those keys from the wrapper turns these
assertions red.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.opencravat_tool import OpenCRAVATTool

pytestmark = pytest.mark.unit


def _tool():
    return OpenCRAVATTool(
        {
            "name": "OpenCRAVAT_annotate_variant",
            "type": "OpenCRAVATTool",
            "fields": {"operation": "annotate_variant"},
            "parameter": {"type": "object", "properties": {}},
        }
    )


# Shaped after the live BRAF V600E crx block (truncated all_mappings).
_ALL_MAPPINGS = {
    "BRAF": [
        [
            "A0A2U3TZI2",
            "p.Val640Glu",
            "missense_variant",
            "ENST00000288602.11",
            "c.1919T>A",
        ],
        ["H7C560", "p.Val600Glu", "missense_variant", "ENST00000496384.7", "c.1799T>A"],
        ["A0A2R8Y467", "", "NMD_transcript_variant", "ENST00000642228.1", "c.*877T>A"],
    ]
}

_PAYLOAD = {
    "crx": {
        "hugo": "BRAF",
        "achange": "p.Val600Glu",
        "cchange": "c.1799T>A",
        "so": "missense_variant",
        "transcript": "ENST00000646891.2",
        "coding": "Yes",
        "exonno": 15,
        "all_mappings": json.dumps(_ALL_MAPPINGS),
        "chrom": "chr7",
        "pos": 140753336,
        "ref_base": "A",
        "alt_base": "T",
    },
    "clinvar": {"sig": "Pathogenic"},
    "module_versions": {},
}


def _resp():
    r = MagicMock()
    r.status_code = 200
    r.raise_for_status = MagicMock()
    r.json.return_value = _PAYLOAD
    return r


class TestPerTranscriptMappingsSurface:
    def test_all_mappings_carries_both_isoform_numberings(self):
        tool = _tool()
        with patch("tooluniverse.opencravat_tool.requests.get", return_value=_resp()):
            result = tool.run(
                {"chrom": "chr7", "pos": 140753336, "ref_base": "A", "alt_base": "T"}
            )

        assert result["status"] == "success"
        mappings = result["data"]["all_mappings"]
        assert mappings, "all_mappings was dropped"
        changes = {m["protein_change"] for m in mappings if m["protein_change"]}
        # The exact drop this guard exists to prevent: only one numbering reached
        # the caller before.
        assert {"p.Val600Glu", "p.Val640Glu"} <= changes
        first = mappings[0]
        assert first["transcript"] == "ENST00000288602.11"
        assert first["coding_change"] == "c.1919T>A"
        assert first["gene"] == "BRAF"

    def test_coding_and_exon_number_surface(self):
        tool = _tool()
        with patch("tooluniverse.opencravat_tool.requests.get", return_value=_resp()):
            result = tool.run(
                {"chrom": "chr7", "pos": 140753336, "ref_base": "A", "alt_base": "T"}
            )

        assert result["data"]["coding"] == "Yes"
        assert result["data"]["exon_number"] == 15

    def test_primary_line_and_annotations_unchanged(self):
        tool = _tool()
        with patch("tooluniverse.opencravat_tool.requests.get", return_value=_resp()):
            result = tool.run(
                {"chrom": "chr7", "pos": 140753336, "ref_base": "A", "alt_base": "T"}
            )

        assert result["data"]["gene"] == "BRAF"
        assert result["data"]["amino_acid_change"] == "p.Val600Glu"
        assert result["data"]["annotations"] == {"clinvar": {"sig": "Pathogenic"}}
