"""GSA must surface the experiments/runs panel, not just file counts.

A GSA accession page carries an "Experiments和Runs信息" panel that is the
substance of a sequencing-archive record: the organism that was sequenced,
the platform it ran on, and the experiment, sample and run accessions that
identify the raw data. The pre-fix wrapper parsed only the basic-info,
publication and download panels, so it returned a title, a BioProject, a file
count/size and download URLs -- and a caller could not tell which species the
accession held or on what instrument it was sequenced.

This test runs against a saved copy of the live CRA002926 page (captured
2026-12-13, Homo sapiens on Illumina HiSeq X Ten) so it is deterministic and
does not depend on GSA's browser-check interstitial.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.gsa_tool import GSATool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/gsa_cra002926.html"


def _config():
    configs = json.loads(
        (ROOT / "src/tooluniverse/data/gsa_tools.json").read_text()
    )
    return next(c for c in configs if c["name"] == "GSA_get_accession")


def _run_on_fixture():
    resp = MagicMock()
    resp.status_code = 200
    resp.text = FIXTURE.read_text(encoding="utf-8")
    resp.raise_for_status.return_value = None
    with patch("tooluniverse.gsa_tool.requests.get", return_value=resp):
        return GSATool(_config()).run({"accession": "CRA002926"})


def test_organism_and_platform_reach_the_caller():
    data = _run_on_fixture()["data"]
    # Dropped entirely on origin/main.
    assert data["organisms"] == ["Homo sapiens"]
    assert "Illumina HiSeq X Ten" in data["platforms"]


def test_experiments_and_runs_are_parsed():
    data = _run_on_fixture()["data"]
    assert data["experiment_count"] == 20
    assert data["run_count"] == 20
    first = data["experiments"][0]
    assert first["experiment_accession"] == "CRX124649"
    assert first["organism"] == "Homo sapiens"
    assert first["platform"] == "Illumina HiSeq X Ten"
    assert first["sample_accession"] == "SAMC199500"
    assert first["runs"][0]["run_accession"] == "CRR150756"
    assert first["runs"][0]["files"] == "CRR150756.bam"


def test_basic_fields_are_still_present():
    # The fix adds panels; it must not drop what the tool already returned.
    data = _run_on_fixture()["data"]
    assert "melanoma" in data["title"].lower()
    assert data["bioproject_accession"] == "PRJCA003017"
    assert data["publication"]["pubmed_id"] == "32984050"
