"""cdc_data_search_datasets must surface the queryable column field names.

The search result returned `columns` built from Socrata's `columns_name` --
the display labels ("Data As Of"). Those cannot be used in a SoQL
`$select`/`$where`/`$group`; the field names the sibling cdc_data_get_dataset
and cdc_data_aggregate tools need are `columns_field_name` ("data_as_of"), and
they were dropped. The tool's own description says to "discover datasets before
querying data", so handing back labels that are not usable in a query is a
silent failure. Also dropped: the per-column datatypes (which columns are
numeric for aggregation), the resource `type` (only a 'dataset' is directly
queryable), and the `provenance`/`attribution` source of the dataset.

Each case names the field and why it is the substance of the answer. All fail
against the pre-fix wrapper, which built a ten-key record without them.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.cdc_tool import CDCRESTTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"

HIT = {
    "resource": {
        "id": "9bhg-hcku",
        "name": "Provisional COVID-19 Deaths by Sex and Age",
        "description": "d",
        "type": "dataset",
        "provenance": "official",
        "attribution": "NCHS/DVS",
        "updatedAt": "2024-01-01T00:00:00.000Z",
        "data_updated_at": "2024-01-02T00:00:00.000Z",
        "download_count": 7,
        "columns_name": ["Data As Of", "State"],
        "columns_field_name": ["data_as_of", "state"],
        "columns_datatype": ["Calendar date", "Text"],
    },
    "classification": {
        "domain_category": "NCHS",
        "domain_tags": ["covid"],
    },
    "permalink": "https://data.cdc.gov/d/9bhg-hcku",
}


def _config(name):
    tools = json.loads((DATA / "cdc_tools.json").read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == name)


def _row():
    response = MagicMock()
    response.json.return_value = {"resultSetSize": 1, "results": [HIT]}
    tool = CDCRESTTool(_config("cdc_data_search_datasets"))
    with patch("tooluniverse.cdc_tool.requests.get", return_value=response):
        return tool.run({"search_query": "covid"})["data"][0]


# field -> (expected value, why it is the substance of the answer)
MEASURED = {
    "column_field_names": (
        ["data_as_of", "state"],
        "SoQL field names needed to query the dataset with the sibling tools",
    ),
    "column_datatypes": (
        ["Calendar date", "Text"],
        "which columns are numeric, needed to aggregate",
    ),
    "type": ("dataset", "only a 'dataset' is directly queryable"),
    "provenance": ("official", "official vs community source"),
    "attribution": ("NCHS/DVS", "source/attribution of the dataset"),
}


@pytest.mark.parametrize(("field", "spec"), sorted(MEASURED.items()))
def test_record_carries_field(field, spec):
    value, reason = spec
    row = _row()
    assert field in row, f"{field} dropped ({reason})"
    assert row[field] == value, f"{field} wrong ({reason})"


def test_field_names_are_distinct_from_display_labels():
    """The whole point: field names differ from the display labels in 'columns'."""
    row = _row()
    assert row["columns"] == ["Data As Of", "State"]
    assert row["column_field_names"] == ["data_as_of", "state"]
    assert row["column_field_names"] != row["columns"]
