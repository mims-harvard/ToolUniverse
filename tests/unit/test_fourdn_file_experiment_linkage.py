"""Guard: FourDN detail tools surface the fields their descriptions promise.

Measured against the live 4DN portal on 2026-12-13:

* ``FourDN_get_file_metadata`` read ``api_data.get("experiment")`` (singular),
  a key the portal never sends for a file -- so the "associated experiment"
  the description promises was ``None`` on every file ever fetched. The real
  linkage is the plural ``experiments`` / ``source_experiments`` /
  ``experiment_sets``. It also dropped ``genome_assembly`` (the reference a
  Hi-C contact matrix's coordinates are on -- meaningless without it) and
  ``open_data_url`` (the public, no-authentication S3 download for released
  files, while the only download surfaced required a 4DN access key).
  ``biosource`` was likewise never a top-level file field and was ``None``
  every call.
* ``FourDN_get_experiment_metadata`` dropped ``experiment_summary`` -- which,
  under the compact frame used here (biosample is a bare @id, biosource empty),
  is the only place the cell type the description promises survives -- and the
  replicate ``experiment_sets`` linkage.

Each fixture below is the shape the live ``frame=object`` response has. The
pre-fix wrapper returns ``experiment: None`` and carries none of the added
keys, so every assertion here is RED on origin/main.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.fourdn_tool import FourDNTool

pytestmark = pytest.mark.unit


def _response(payload):
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.json.return_value = payload
    response.url = "https://data.4dnucleome.org/"
    return response


# A processed Hi-C file record as data.4dnucleome.org/<acc>/?frame=object
# returns it (keys trimmed to the ones under test; note: no singular
# "experiment" key and no "biosource" key -- those never exist on a file).
_FILE_RECORD = {
    "accession": "4DNFIQEWJ3AN",
    "file_type": "contact list",
    "file_format": "/file-formats/pairs/",
    "file_size": 123456789,
    "description": "Hi-C contact list",
    "status": "released",
    "genome_assembly": "GRCh38",
    "experiments": ["/experiments-hi-c/4DNEXHVF8WA9/"],
    "source_experiments": [
        "a5da4aa3-dfaa-468b-813f-e58cb150fc5f",
        "d482561b-d7d2-444a-8cb8-006bbb6a56f7",
    ],
    "experiment_sets": ["/experiment-set-replicates/4DNESDADW6RV/"],
    "open_data_url": "https://4dn-open-data-public.s3.amazonaws.com/x.pairs.gz",
}

_EXPERIMENT_RECORD = {
    "accession": "4DNEXHVF8WA9",
    "experiment_type": "/experiment-types/in-situ-hi-c/",
    "experiment_summary": "in situ Hi-C on cerebellar granule neuron - 14 days old with MboI",
    "biosample": "/biosamples/4DNBS8VMN859/",
    "status": "released",
    "files": ["/files-fastq/4DNFIAXVZ84Z/"],
    "experiment_sets": ["/experiment-set-replicates/4DNESDADW6RV/"],
}


def _file_tool():
    return FourDNTool(
        {"name": "FourDN_get_file_metadata", "fields": {"operation": "get_file_metadata"}}
    )


def _experiment_tool():
    return FourDNTool(
        {
            "name": "FourDN_get_experiment_metadata",
            "fields": {"operation": "get_experiment_metadata"},
        }
    )


@patch("tooluniverse.fourdn_tool.requests.get")
def test_file_metadata_surfaces_real_experiment_linkage(mock_get):
    """The plural experiment linkage replaces the always-None singular read."""
    mock_get.return_value = _response(_FILE_RECORD)
    data = _file_tool().run(
        {"operation": "get_file_metadata", "file_accession": "4DNFIQEWJ3AN"}
    )["data"]

    # The old singular "experiment" (always None) and the always-None
    # "biosource" must be gone, replaced by the linkage the portal actually
    # sends.
    assert "experiment" not in data
    assert "biosource" not in data
    assert data["experiments"] == ["/experiments-hi-c/4DNEXHVF8WA9/"]
    assert data["source_experiments"] == [
        "a5da4aa3-dfaa-468b-813f-e58cb150fc5f",
        "d482561b-d7d2-444a-8cb8-006bbb6a56f7",
    ]
    assert data["experiment_sets"] == ["/experiment-set-replicates/4DNESDADW6RV/"]


@patch("tooluniverse.fourdn_tool.requests.get")
def test_file_metadata_surfaces_assembly_and_public_download(mock_get):
    """genome_assembly and the public open_data_url reach the caller."""
    mock_get.return_value = _response(_FILE_RECORD)
    data = _file_tool().run(
        {"operation": "get_file_metadata", "file_accession": "4DNFIQEWJ3AN"}
    )["data"]

    # Genome assembly: coordinates are meaningless without it.
    assert data["genome_assembly"] == "GRCh38"
    # Public no-auth download, distinct from the auth-only @@download URL.
    assert data["open_data_url"] == (
        "https://4dn-open-data-public.s3.amazonaws.com/x.pairs.gz"
    )
    assert data["download_url"].endswith("/@@download")


@patch("tooluniverse.fourdn_tool.requests.get")
def test_experiment_metadata_surfaces_summary_and_sets(mock_get):
    """experiment_summary (cell type) and experiment_sets reach the caller."""
    mock_get.return_value = _response(_EXPERIMENT_RECORD)
    data = _experiment_tool().run(
        {
            "operation": "get_experiment_metadata",
            "experiment_accession": "4DNEXHVF8WA9",
        }
    )["data"]

    # experiment_summary is where the cell type survives under frame=object.
    assert data["experiment_summary"] == (
        "in situ Hi-C on cerebellar granule neuron - 14 days old with MboI"
    )
    assert data["experiment_sets"] == ["/experiment-set-replicates/4DNESDADW6RV/"]
