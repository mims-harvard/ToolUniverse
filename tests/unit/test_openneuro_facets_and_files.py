"""OpenNeuro: facet spellings, private padding, and the full file tree."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.openneuro_tool import OpenNeuroTool

pytestmark = pytest.mark.unit

_CONFIG = Path(__file__).resolve().parents[2] / "src/tooluniverse/data"
_TOOLS = {
    t["name"]: t for t in json.loads((_CONFIG / "openneuro_tools.json").read_text())
}


def _run(name, arguments, answer):
    """Run a tool; return its result and the variables of each request."""
    sent = []

    def post(url, json=None, timeout=None, **_):
        sent.append(json)
        response = MagicMock(ok=True, status_code=200)
        response.json.return_value = answer(json)
        return response

    with (
        patch("tooluniverse.openneuro_tool.requests.post", post),
        patch("tooluniverse.graphql_tool.requests.post", post),
    ):
        return OpenNeuroTool(_TOOLS[name]).run(arguments), sent


def _search_answer(count):
    def answer(request):
        n = count(request["variables"].get("q") or request["variables"]["query"])
        page = {"count": n, "hasNextPage": False, "endCursor": None}
        return {
            "data": {"participantCount": 1, "advancedSearch": {"pageInfo": page, "edges": []}}
        }

    return answer


@pytest.mark.parametrize(
    "given, sent_as",
    [
        ({"modality": "EEG"}, {"modality": "eeg"}),
        ({"modality": "fMRI"}, {"modality": "mri"}),
        ({"sex": "female"}, {"sex": "Female"}),
        ({"species": "Human"}, {"species": "human"}),
        ({"bidsDatasetType": "Raw"}, {"bidsDatasetType": "raw"}),
    ],
)
def test_facets_use_the_spelling_the_index_stores(given, sent_as):
    _, sent = _run("OpenNeuro_advanced_search", given, _search_answer(lambda q: 1))
    query = sent[0]["variables"]["query"]
    assert sent_as.items() <= query.items()
    assert query["publicOnly"] is True


def test_unknown_sex_is_refused_not_ignored():
    result, sent = _run(
        "OpenNeuro_advanced_search", {"sex": "x"}, _search_answer(lambda q: 1)
    )
    assert result["status"] == "error"
    assert sent == []


def test_other_diagnosis_spellings_are_reported():
    counts = {"epilepsy": 4, "Epilepsy": 27}
    result, _ = _run(
        "OpenNeuro_advanced_search",
        {"diagnosis": "epilepsy"},
        _search_answer(lambda q: counts.get(q["diagnosis"], 0)),
    )
    assert result["metadata"]["total_results"] == 4
    assert result["metadata"]["other_diagnosis_spellings"] == {"Epilepsy": 27}


def _files_answer(request):
    def item(name, size=10, folder=False):
        return {"id": f"id-{name}", "filename": name, "size": size, "directory": folder}

    variables = request["variables"]
    tree, recursive = variables.get("tree"), variables["recursive"]
    bold = "func/run_bold.nii.gz"
    if tree == "id-sub-02":
        files = [item(bold)] if recursive else [item("func", 0, True)]
    elif recursive:
        files = [item("README", 5)] + [item(f"sub-0{i}/{bold}") for i in (1, 2, 3)]
    else:
        files = [item("README", 5)] + [item(f"sub-0{i}", 0, True) for i in (1, 2, 3)]
    return {"data": {"snapshot": {"id": "ds:1", "tag": "1", "files": files}}}


BASE = {"datasetId": "ds", "tag": "1"}
FILES = "OpenNeuro_get_snapshot_files"


def test_snapshot_files_reach_into_folders_and_are_paged():
    result, _ = _run(FILES, {**BASE, "limit": 2}, _files_answer)
    meta = result["metadata"]
    assert (meta["total_files"], meta["total_bytes"]) == (4, 35)
    assert (meta["returned"], meta["next_offset"]) == (2, 2)

    result, _ = _run(FILES, {**BASE, "path_contains": "SUB-02"}, _files_answer)
    files = result["data"]["snapshot"]["files"]
    assert [f["filename"] for f in files] == ["sub-02/func/run_bold.nii.gz"]
    assert result["metadata"]["has_more"] is False


def test_folder_reads_only_that_folder_and_keeps_full_paths():
    result, sent = _run(FILES, {**BASE, "folder": "sub-02"}, _files_answer)
    files = result["data"]["snapshot"]["files"]
    assert [f["filename"] for f in files] == ["sub-02/func/run_bold.nii.gz"]
    assert [s["variables"]["recursive"] for s in sent] == [False, True]

    result, _ = _run(FILES, {**BASE, "folder": "sub-09"}, _files_answer)
    assert result["status"] == "error"
    assert "sub-01" in result["error"]
