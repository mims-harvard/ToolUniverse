"""A 4DN experiment's processed output never reached the caller.

FourDN_get_experiment_metadata read the portal's "files" list and fell back to
"processed_files" only when that list was empty::

    files = api_data.get("files", [])
    if not files:
        files = api_data.get("processed_files", [])

A 4DN experiment keeps its submitted reads and its processed output in two
separate lists, and most carry both: of 60 experiments read from the portal on
2026-12-29, 35 held both and none held processed files alone, so the fallback
never fired and 57 processed files were dropped across those 35. Those are the
contact matrices, TAD calls and compartment annotations the tool exists to
find. Live before the change, 4DNEXUXHID4L answered two fastq references and
nothing else, while the portal lists four /files-processed/ references too.

No network: the portal response is faked.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.fourdn_tool import FourDNTool

pytestmark = pytest.mark.unit


# Trimmed from the live record of 4DNEXUXHID4L (frame=object, where each file
# is an @id reference).
EXPERIMENT = {
    "accession": "4DNEXUXHID4L",
    "experiment_type": "/experiment-types/rna-seq/",
    "experiment_summary": "RNA-seq on H1-hESC",
    "biosample": "/biosamples/4DNBS1234567/",
    "status": "released",
    "files": [
        "/files-fastq/4DNFI9GLSQAI/",
        "/files-fastq/4DNFIO8RRSJ2/",
    ],
    "processed_files": [
        "/files-processed/4DNFIULQE146/",
        "/files-processed/4DNFIJM13WSL/",
        "/files-processed/4DNFIKZXF6PK/",
        "/files-processed/4DNFIE3L3S4V/",
    ],
    "experiment_sets": ["/experiment-set-replicates/4DNESABCDEFG/"],
}


@pytest.fixture
def portal(monkeypatch):
    def fake_get(url, **kwargs):
        return SimpleNamespace(
            status_code=200,
            url=url,
            json=lambda: EXPERIMENT,
            raise_for_status=lambda: None,
        )

    monkeypatch.setattr("tooluniverse.fourdn_tool.requests.get", fake_get)


def _answer():
    tool = FourDNTool({"name": "FourDN_get_experiment_metadata"})
    answer = tool.run(
        {
            "operation": "get_experiment_metadata",
            "experiment_accession": "4DNEXUXHID4L",
        }
    )
    assert answer.get("status") == "success", answer
    return answer["data"]


def test_the_processed_output_is_reported(portal):
    assert _answer()["processed_files"] == [
        "/files-processed/4DNFIULQE146/",
        "/files-processed/4DNFIJM13WSL/",
        "/files-processed/4DNFIKZXF6PK/",
        "/files-processed/4DNFIE3L3S4V/",
    ]


def test_the_submitted_reads_are_still_reported_separately(portal):
    answer = _answer()

    assert answer["files"] == [
        "/files-fastq/4DNFI9GLSQAI/",
        "/files-fastq/4DNFIO8RRSJ2/",
    ]
    assert answer["processed_files"] != answer["files"]


def test_the_size_of_each_list_is_disclosed(portal):
    assert _answer()["file_counts"] == {
        "files": 2,
        "processed_files": 4,
        "other_processed_files": 0,
    }
