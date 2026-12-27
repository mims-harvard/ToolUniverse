"""Unit tests for the FactorBook GraphQL tools.

Cover dispatch, argument validation, GraphQL error handling, and the two
FactorBook-specific wire quirks: the ``peaksrange.data`` JSON scalar and the
``meme_motifs`` list-typed arguments (peaks_accession/factor/cell_type), which
must be sent as single-element lists or the API rejects the query with HTTP 400.
"""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.factorbook_tool import FactorBookTool

pytestmark = pytest.mark.unit


def _tool():
    return FactorBookTool({"name": "FactorBook", "fields": {}})


def _resp(body, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = body
    return resp


def test_unknown_operation_errors():
    result = _tool().run({"operation": "nope"})
    assert result["status"] == "error"
    assert "operation" in result["error"].lower()


def test_peaks_requires_coordinates():
    result = _tool().run({"operation": "get_tf_peaks_in_region", "chrom": "chr1"})
    assert result["status"] == "error"
    assert "chrom, start and end" in result["error"]


def test_peaks_rejects_inverted_region():
    result = _tool().run(
        {
            "operation": "get_tf_peaks_in_region",
            "chrom": "chr1",
            "start": 500,
            "end": 100,
        }
    )
    assert result["status"] == "error"
    assert "start must be less than end" in result["error"]


def test_peaks_parses_scalar_data_block():
    tool = _tool()
    body = {
        "data": {
            "peaksrange": {
                "error": None,
                "data": [
                    {
                        "experiment_accession": "ENCSR000EGM",
                        "file_accession": "ENCFF660GHM",
                        "chrom": "chr1",
                        "chrom_start": 1062553,
                        "chrom_end": 1062793,
                        "target": "CTCF",
                        "biosample": "K562",
                    }
                ],
            }
        }
    }
    with patch.object(tool.session, "post", return_value=_resp(body)) as post:
        result = tool.run(
            {
                "operation": "get_tf_peaks_in_region",
                "chrom": "chr1",
                "start": 1000000,
                "end": 1300000,
                "target": "CTCF",
            }
        )
    assert result["status"] == "success"
    assert result["count"] == 1
    assert result["region"] == "chr1:1000000-1300000"
    assert result["peaks"][0]["file_accession"] == "ENCFF660GHM"
    # Region sent as the ChromosomeRangeInput list the API expects.
    sent = json.loads(json.dumps(post.call_args.kwargs["json"]["variables"]))
    assert sent["range"] == [
        {"chrom": "chr1", "chrom_start": 1000000, "chrom_end": 1300000}
    ]


def test_datasets_requires_target():
    result = _tool().run({"operation": "list_tf_datasets"})
    assert result["status"] == "error"
    assert "target is required" in result["error"]


def test_datasets_reports_total_and_slices_to_limit():
    tool = _tool()
    datasets = [
        {"accession": f"ENCSR{i:03d}", "target": "CTCF", "biosample": "K562"}
        for i in range(10)
    ]
    body = {
        "data": {
            "peakDataset": {
                "counts": {"total": 442, "biosamples": 167, "targets": 1},
                "datasets": datasets,
            }
        }
    }
    with patch.object(tool.session, "post", return_value=_resp(body)):
        result = tool.run(
            {"operation": "list_tf_datasets", "target": "CTCF", "limit": 3}
        )
    assert result["status"] == "success"
    assert result["total_datasets"] == 442
    assert result["returned"] == 3
    assert len(result["datasets"]) == 3


def test_motifs_requires_an_identifier():
    result = _tool().run({"operation": "get_peak_motifs"})
    assert result["status"] == "error"
    assert "peaks_accession" in result["error"]


def test_motifs_wraps_list_arguments():
    tool = _tool()
    body = {
        "data": {
            "meme_motifs": [
                {
                    "name": "RCCASYAGRGGGCGC",
                    "factor": "CTCF",
                    "cell_type": "K562",
                    "peaks_accession": "ENCFF660GHM",
                    "consensus_regex": "[ag]cca[cg][ct]ag[ag]gggcgc",
                    "e_value": 7.1e-156,
                    "sites": 308,
                }
            ]
        }
    }
    with patch.object(tool.session, "post", return_value=_resp(body)) as post:
        result = tool.run(
            {"operation": "get_peak_motifs", "peaks_accession": "ENCFF660GHM"}
        )
    assert result["status"] == "success"
    assert result["count"] == 1
    variables = post.call_args.kwargs["json"]["variables"]
    # peaks_accession must be a single-element list, not a bare string.
    assert variables["peaks_accession"] == ["ENCFF660GHM"]


def test_graphql_error_returned_as_error_dict():
    tool = _tool()
    body = {"errors": [{"message": "Something bad"}]}
    with patch.object(tool.session, "post", return_value=_resp(body)):
        result = tool.run(
            {
                "operation": "get_tf_peaks_in_region",
                "chrom": "chr1",
                "start": 1,
                "end": 2,
            }
        )
    assert result["status"] == "error"
    assert "Something bad" in result["error"]


def test_http_error_returned_as_error_dict():
    tool = _tool()
    with patch.object(tool.session, "post", return_value=_resp({}, status=500)):
        result = tool.run({"operation": "list_tf_datasets", "target": "CTCF"})
    assert result["status"] == "error"
    assert "HTTP 500" in result["error"]
