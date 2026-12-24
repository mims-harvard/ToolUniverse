"""ESMFold_predict_structure answers from the public Atlas, with no key.

The keyless ``api.esmatlas.com/foldSequence`` endpoint this tool posted to was
retired and answers 410 Gone, so every call failed, with an error that read
like an outage. The tool had no test of its own, which is part of why that went
unnoticed.

It now asks the public ESM Protein Atlas for a stored ESMFold prediction of the
exact sequence -- one keyless request, keyed by the MD5 of the sequence -- and
turns a miss into advice naming each route that still folds. These tests pin
both halves, and that no request carries credentials.
"""

import hashlib
import io
import json
import urllib.error
from pathlib import Path

import pytest

from tooluniverse.esmfold_tool import (
    ATLAS_PROTEIN_URL,
    BIOHUB_FOLD_URL,
    ESMFoldTool,
)

pytestmark = pytest.mark.unit

SEQUENCE = "MVLSPADKTNVKAAWGKVGAHAGEYGAEALERMFLSFPTTKTYFPHFDLSH"
HASH = hashlib.md5(SEQUENCE.encode()).hexdigest()

PDB_TEXT = "\n".join(
    [
        "REMARK   0 TEST",
        "ATOM      1  N   MET A   1       0.000   0.000   0.000  1.00  0.53           N",
        "ATOM      2  CA  MET A   1       0.000   0.000   0.000  1.00  0.53           C",
        "ATOM      3  CA  VAL A   2       0.000   0.000   0.000  1.00  0.95           C",
        "ATOM      4  CA  LEU A   3       0.000   0.000   0.000  1.00  0.40           C",
        "END",
    ]
)


class _FakeHTTP:
    """Stand in for urlopen, recording the request it was given."""

    def __init__(self, payload=None, error=None):
        self.payload = payload
        self.error = error
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        if self.error is not None:
            raise self.error
        body = json.dumps(self.payload).encode()
        stream = io.BytesIO(body)
        stream.__enter__ = lambda: stream
        stream.__exit__ = lambda *a: None
        return stream


@pytest.fixture
def fake_urlopen(monkeypatch):
    def install(payload=None, error=None):
        fake = _FakeHTTP(payload=payload, error=error)
        monkeypatch.setattr("tooluniverse.esmfold_tool.urllib.request.urlopen", fake)
        return fake

    return install


def test_the_retired_endpoint_is_gone_from_the_source():
    source = (
        Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "esmfold_tool.py"
    ).read_text()
    assert "https://api.esmatlas.com" not in source
    assert ATLAS_PROTEIN_URL.startswith("https://biohub.ai/")
    assert BIOHUB_FOLD_URL.startswith("https://biohub.ai/")


def test_a_stored_prediction_is_returned_without_credentials(fake_urlopen):
    fake = fake_urlopen(payload={"pdb": PDB_TEXT, "protein_hash": HASH})
    result = ESMFoldTool().run({"sequence": SEQUENCE})
    assert result["status"] == "success", result
    data = result["data"]
    assert data["pdb_text"] == PDB_TEXT
    assert data["protein_hash"] == HASH
    assert "no key required" in data["source"]
    assert "not folded on this call" in data["source"]

    (request,) = fake.requests
    assert request.full_url == ATLAS_PROTEIN_URL.format(hash=HASH)
    assert not any(header.lower() == "authorization" for header in request.headers), (
        request.headers
    )


def test_the_sequence_is_looked_up_by_its_md5(fake_urlopen):
    """The Atlas key is the MD5 of the sequence, so no resolver call is needed."""
    fake = fake_urlopen(payload={"pdb": PDB_TEXT})
    ESMFoldTool().run({"sequence": f">header\n{SEQUENCE.lower()}\n"})
    assert fake.requests[0].full_url.endswith(f"/proteins/{HASH}")


def test_the_plddt_summary_is_computed_from_the_b_factor_column(fake_urlopen):
    fake_urlopen(payload={"pdb": PDB_TEXT})
    data = ESMFoldTool().run({"sequence": SEQUENCE})["data"]
    assert [r["plddt"] for r in data["per_residue_plddt"]] == [0.53, 0.95, 0.4]
    assert data["mean_plddt"] == pytest.approx(0.63, abs=0.005)
    # Thresholds are 0.70 / 0.90 / 0.50 on the 0-1 scale.
    assert data["confident_residues"] == 1
    assert data["very_confident_residues"] == 1
    assert data["low_confidence_residues"] == 1


def test_a_sequence_the_atlas_does_not_hold_names_every_route_that_folds(
    fake_urlopen,
):
    """A miss must be actionable, not an outage-shaped error."""
    fake_urlopen(
        error=urllib.error.HTTPError(
            url="x", code=404, msg="Not Found", hdrs=None, fp=None
        )
    )
    result = ESMFoldTool().run({"sequence": SEQUENCE})
    assert result["status"] == "error"
    error = result["error"]
    assert BIOHUB_FOLD_URL in error
    assert "ESM_API_KEY" in error
    assert "NvidiaNIM_esmfold" in error
    assert "esmfold2" in error
    assert "ESMAtlas_get_structure" in error
    assert result["protein_hash"] == HASH


def test_a_record_with_no_structure_is_treated_as_a_miss(fake_urlopen):
    fake_urlopen(payload={"pdb": None})
    result = ESMFoldTool().run({"sequence": SEQUENCE})
    assert result["status"] == "error"
    assert "has to be folded" in result["error"]


def test_a_server_error_is_reported_as_itself_not_as_a_miss(fake_urlopen):
    fake_urlopen(
        error=urllib.error.HTTPError(
            url="x", code=503, msg="Service Unavailable", hdrs=None, fp=None
        )
    )
    result = ESMFoldTool().run({"sequence": SEQUENCE})
    assert result["status"] == "error"
    assert "503" in result["error"]
    assert "has to be folded" not in result["error"]


def test_input_validation_still_runs_before_any_request(fake_urlopen):
    fake = fake_urlopen(payload={"pdb": PDB_TEXT})
    assert ESMFoldTool().run({"sequence": ""})["status"] == "error"
    assert ESMFoldTool().run({"sequence": "MVLSP"})["status"] == "error"
    assert ESMFoldTool().run({"sequence": "MVLSPADKTNJJJ"})["status"] == "error"
    assert ESMFoldTool().run({"sequence": "M" * 801})["status"] == "error"
    assert fake.requests == []
