"""UCSCCellBrowser_get_dataset must surface the catalogue fields it declares.

A leaf dataset's per-dataset ``dataset.json`` carries the same fields a search
row does -- notably ``sampleCount`` (the cell count a single-cell dataset is
chosen by) and ``hasFiles`` (the downloadable files, which tell a browsable
dataset from a fetchable one). The detail object's return_schema declares both,
plus assays / life_stages / projects / domains / tags / collection_count, but
_get_dataset used to return only name/label/abstract/organisms/body_parts/
diseases/parents/child_datasets -- dropping every one of them in silence.

Measured value is the reason per entry below; restore the old projection (drop
_summarize_dataset from _get_dataset) and this goes red.
"""

from unittest.mock import Mock

import pytest

from tooluniverse.ucsc_cell_browser_tool import UCSCCellBrowserTool

pytestmark = pytest.mark.unit

# field -> the value the mocked leaf detail answers, and why it matters.
_DECLARED_DETAIL_FIELDS = {
    "sample_count": 4261,  # how many cells; the first thing the dataset is chosen by
    "has_files": [
        "exprMatrix"
    ],  # which files exist, so it can be fetched not just browsed
    "assays": ["10x"],  # the single-cell assay used
    "life_stages": ["adult"],  # developmental stage profiled
    "projects": ["CIRM"],  # the project that produced it
    "domains": ["neuroscience"],  # the scientific domain
    "tags": ["smartseq"],  # catalogue tags
}


def _leaf_detail_response():
    response = Mock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "name": "cortex-dev",
        "shortLabel": "Cortex development",
        "organisms": ["Human (H. sapiens)"],
        "body_parts": ["cortex"],
        "diseases": ["Healthy"],
        "sampleCount": 4261,
        "hasFiles": ["exprMatrix"],
        "assays": ["10x"],
        "life_stages": ["adult"],
        "projects": ["CIRM"],
        "domains": ["neuroscience"],
        "tags": ["smartseq"],
        "parents": [["", "All Datasets"]],
        # leaf dataset: no child datasets
    }
    return response


def test_get_dataset_surfaces_declared_catalogue_fields(monkeypatch) -> None:
    monkeypatch.setattr(
        "tooluniverse.ucsc_cell_browser_tool.requests.get",
        Mock(return_value=_leaf_detail_response()),
    )
    tool = UCSCCellBrowserTool({"fields": {"operation": "get_dataset"}})

    result = tool.run({"name": "cortex-dev"})
    assert result["status"] == "success"
    data = result["data"]

    for field, expected in _DECLARED_DETAIL_FIELDS.items():
        assert field in data, f"get_dataset dropped declared field {field!r}"
        assert data[field] == expected, (
            f"get_dataset returned {data[field]!r} for {field!r}, expected {expected!r}"
        )

    # The detail-only fields stay too.
    assert data["name"] == "cortex-dev"
    assert data["abstract"] is None  # absent upstream -> explicit None
    assert data["parents"] == [{"name": None, "label": "All Datasets"}]
    assert data["child_datasets"] == []
