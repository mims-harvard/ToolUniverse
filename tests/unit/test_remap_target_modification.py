"""ReMap_list_datasets_for_target surfaced biotype_modification (the cell-line
side treatment) but dropped the parallel target_modification -- the modified
state of the TF itself. For ESR1 that field carries the endocrine-resistance
mutation (Y537S, D538G, ...) or phospho-state (pS118); it is what makes a
mutant dataset a different measurement from the wild-type one of the same
experiment and cell line. Dropping it merged them into rows that were
indistinguishable outside the free-text dataset_name.

Measured live on 2026-12-12: ESR1 (taxid 9606) returns datasets with
target_modification in {'', 'P118', 'Y537S', 'Y537C', 'D538G', 'Y537N',
'pS118', 'PCDH11X'}; FOXA1 returns '' for every dataset.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.remap_tool import ReMapRESTTool

pytestmark = pytest.mark.unit

# A trimmed copy of the real ReMap findByTarget payload for ESR1/GSE94493:
# three datasets of one experiment and cell line (MCF-7) that differ only by
# the ESR1 mutation they carry.
_ESR1_PAYLOAD = {
    "ESR1": {
        "target": "ESR1",
        "datasets": [
            {
                "dataset_name": "GSE94493.ESR1_Y537S.MCF-7_dox",
                "target_modification": "Y537S",
                "biotype_name": "MCF-7",
                "biotype_modification": "dox",
                "dataset_source": "GEO",
                "bed_url": "http://example.invalid/Y537S.bed.gz",
            },
            {
                "dataset_name": "GSE94493.ESR1_D538G.MCF-7_dox",
                "target_modification": "D538G",
                "biotype_name": "MCF-7",
                "biotype_modification": "dox",
                "dataset_source": "GEO",
                "bed_url": "http://example.invalid/D538G.bed.gz",
            },
            {
                "dataset_name": "GSE23852.FOXA1.MCF-7_ETOH",
                "target_modification": "",
                "biotype_name": "MCF-7",
                "biotype_modification": "ETOH",
                "dataset_source": "GEO",
                "bed_url": "http://example.invalid/native.bed.gz",
            },
        ],
    }
}


def _tool():
    return ReMapRESTTool({"name": "ReMap_list_datasets_for_target", "fields": {}})


def _run():
    tool = _tool()
    resp = MagicMock()
    resp.json.return_value = _ESR1_PAYLOAD
    resp.raise_for_status.return_value = None
    with patch.object(tool.session, "get", return_value=resp):
        return tool._list_datasets_for_target({"target": "ESR1"})


def test_target_modification_is_surfaced():
    rows = _run()["data"]["datasets"]
    assert all("target_modification" in r for r in rows), (
        "target_modification dropped; ESR1 mutant and wild-type datasets are "
        "indistinguishable outside dataset_name"
    )


def test_target_modification_carries_the_esr1_mutation():
    by_name = {r["dataset_name"]: r for r in _run()["data"]["datasets"]}
    assert by_name["GSE94493.ESR1_Y537S.MCF-7_dox"]["target_modification"] == "Y537S"
    assert by_name["GSE94493.ESR1_D538G.MCF-7_dox"]["target_modification"] == "D538G"


def test_two_datasets_differ_only_by_target_modification():
    # Same experiment, cell line and biotype_modification: without
    # target_modification the two rows would read as duplicates.
    rows = _run()["data"]["datasets"]
    y537s = next(r for r in rows if r["dataset_name"].endswith("ESR1_Y537S.MCF-7_dox"))
    d538g = next(r for r in rows if r["dataset_name"].endswith("ESR1_D538G.MCF-7_dox"))
    assert y537s["biotype"] == d538g["biotype"]
    assert y537s["biotype_modification"] == d538g["biotype_modification"]
    assert y537s["target_modification"] != d538g["target_modification"]


def test_native_target_modification_is_null_not_empty_string():
    """A dataset of the unmodified factor reports null, not ReMap's ''."""
    rows = _run()["data"]["datasets"]
    native = next(r for r in rows if r["dataset_name"].startswith("GSE23852.FOXA1"))
    assert native["target_modification"] is None
