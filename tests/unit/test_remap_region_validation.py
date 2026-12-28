"""Round 84: ReMap_get_peaks_in_region accepted an inverted region
(start >= end, e.g. "chr1:1010000-1000000") as valid format and silently
forwarded it to the ReMap REST API, which returns HTTP 200 with zero peaks
for it -- indistinguishable from "this valid, modest region genuinely has no
ChIP-seq peaks." Fixed by validating start < end alongside the existing
chrom:start-end format check.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.remap_tool import ReMapRESTTool

pytestmark = pytest.mark.unit


def _tool():
    return ReMapRESTTool({"name": "ReMap_get_peaks_in_region", "fields": {}})


def test_inverted_region_rejected():
    tool = _tool()
    result = tool._get_peaks_in_region({"region": "chr1:1010000-1000000"})
    assert result["status"] == "error"
    assert "start must be less than end" in result["error"]


def test_zero_width_region_rejected():
    tool = _tool()
    result = tool._get_peaks_in_region({"region": "chr1:1000000-1000000"})
    assert result["status"] == "error"
    assert "start must be less than end" in result["error"]


def test_malformed_region_still_rejected():
    tool = _tool()
    result = tool._get_peaks_in_region({"region": "not-a-region"})
    assert result["status"] == "error"
    assert "Invalid region format" in result["error"]


def test_valid_region_still_reaches_the_api():
    tool = _tool()
    resp = MagicMock()
    resp.json.return_value = {"peaks": []}
    resp.raise_for_status.return_value = None
    with patch.object(tool.session, "get", return_value=resp) as get:
        result = tool._get_peaks_in_region({"region": "chr1:1000000-1010000"})
    assert result["status"] == "success"
    assert "chr1:1000000-1010000" in get.call_args.args[0]


def test_region_without_the_chr_prefix_reaches_the_catalog_prefixed():
    """ReMap keys its catalog on UCSC-style chromosome names.

    Measured live 2026-12-28 against
    https://remap-rest.univ-amu.fr/api/V1/get_peaks/2022/hg38/all/<region>:
    "1:1000000-1002000" answers HTTP 200 with size 0 and no peaks, while
    "chr1:1000000-1002000" answers with size 5214. The bare name produced a
    successful "no transcription factor binds here" for a locus bound by
    thousands of peaks.
    """
    tool = _tool()
    resp = MagicMock()
    resp.json.return_value = {"region": "chr1:1000000-1002000", "size": 0, "peaks": []}
    resp.raise_for_status.return_value = None
    with patch.object(tool.session, "get", return_value=resp) as get:
        result = tool._get_peaks_in_region({"region": "1:1000000-1002000"})
    assert result["status"] == "success"
    assert "/chr1:1000000-1002000?" in get.call_args.args[0], (
        "the bare chromosome name went to ReMap, which answers with no peaks"
    )
    # The caller still sees what they asked for, distinct from what was sent.
    assert result["data"]["requested_region"] == "1:1000000-1002000"
    assert result["data"]["region"] == "chr1:1000000-1002000"


def test_an_already_prefixed_region_is_unchanged():
    tool = _tool()
    resp = MagicMock()
    resp.json.return_value = {"peaks": []}
    resp.raise_for_status.return_value = None
    with patch.object(tool.session, "get", return_value=resp) as get:
        result = tool._get_peaks_in_region({"region": "chrX:1000-2000"})
    assert "/chrX:1000-2000?" in get.call_args.args[0]
    assert result["data"]["requested_region"] == "chrX:1000-2000"


def test_a_chromosome_the_assembly_does_not_have_is_refused():
    """ReMap answers an unknown chromosome with an empty peak list.

    Measured live 2026-12-28: "chrZZ:1000-2000" on hg38 returns HTTP 200 with
    size 0 and no peaks, exactly as an interval with no binding would, so a
    typo read as a finding.
    """
    tool = _tool()
    with patch.object(tool.session, "get") as get:
        result = tool._get_peaks_in_region({"region": "chrZZ:1000-2000"})
    assert result["status"] == "error"
    assert "Unknown chromosome" in result["error"]
    get.assert_not_called()


def test_chromosome_20_is_fine_for_human_but_not_for_mouse():
    tool = _tool()
    resp = MagicMock()
    resp.json.return_value = {"peaks": []}
    resp.raise_for_status.return_value = None
    with patch.object(tool.session, "get", return_value=resp):
        human = tool._get_peaks_in_region({"region": "20:1000-2000"})
    assert human["status"] == "success"
    mouse = tool._get_peaks_in_region({"region": "20:1000-2000", "assembly": "mm10"})
    assert mouse["status"] == "error"


def test_the_name_goes_out_as_remap_writes_it():
    """Live 2026-12-28: MT gave 0 peaks where chrM has 25,772; CHR1 gave none."""
    tool = _tool()
    resp = MagicMock()
    resp.json.return_value = {"peaks": []}
    resp.raise_for_status.return_value = None
    for given, sent in (("MT", "chrM"), ("chrMT", "chrM"), ("CHR1", "chr1"), ("chrx", "chrX")):
        with patch.object(tool.session, "get", return_value=resp) as get:
            tool._get_peaks_in_region({"region": f"{given}:1000-2000"})
        assert f"/{sent}:1000-2000?" in get.call_args.args[0]
