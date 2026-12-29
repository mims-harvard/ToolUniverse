"""WHOGHO_get_indicator_data asks GHO for the columns that vary.

Measured on origin/main with
``{"indicator_code": "WHOSIS_000001", "filter": "TimeDim eq 2020",
"top": 50}``: 50 rows of 25 columns, of which 15 held the same value in
every row and 7 were null in every row. Those 15 were 18,250 of the
30,809 characters of rows -- 59% of the answer spent restating
``IndicatorCode``, ``TimeDim``, ``Date`` and friends 50 times over. On
the hosted service, where one answer is capped at 50,000 characters,
that is what pushes real observations out of the answer.

The remedy is server-side: GHO's OData endpoint honours ``$select``, so
the tool now names the ten columns its description promises and offers
``select`` for a caller who wants the rest (``select="*"`` for all 25).
Nothing is lost -- the indicator code the caller asked for is still in
the envelope's echoed ``url``, and ``@odata.context`` names the
projection.

The fake GHO below honours ``$select`` the way the live service does, so
these tests fail on a build that never sends it: the rows come back
25 columns wide.
"""

import json
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlencode, urlparse

import pytest

from tooluniverse.base_rest_tool import BaseRESTTool

pytestmark = pytest.mark.unit

# The ten columns the tool's description promises.
DEFAULT_SELECT = (
    "SpatialDim,SpatialDimType,ParentLocation,TimeDim,Dim1,Dim1Type,"
    "Value,NumericValue,Low,High"
)

# One row as GHO serves it with no $select: 25 columns, of which only
# SpatialDim/ParentLocation/Dim1/Value/NumericValue/Low/High differ
# between rows of a year-filtered answer.
_FULL_ROW = {
    "Id": 5638229,
    "IndicatorCode": "WHOSIS_000001",
    "SpatialDimType": "COUNTRY",
    "SpatialDim": "AFG",
    "TimeDimType": "YEAR",
    "ParentLocationCode": "EMR",
    "ParentLocation": "Eastern Mediterranean",
    "Dim1Type": "SEX",
    "Dim1": "SEX_BTSX",
    "TimeDim": 2020,
    "Dim2Type": None,
    "Dim2": None,
    "Dim3Type": None,
    "Dim3": None,
    "DataSourceDimType": None,
    "DataSourceDim": None,
    "Value": "60.9 [58.3-63.6]",
    "NumericValue": 60.9,
    "Low": 58.3,
    "High": 63.6,
    "Comments": None,
    "Date": "2026-10-01T16:11:13.08+02:00",
    "TimeDimensionValue": "2020",
    "TimeDimensionBegin": "2020-01-01T00:00:00+01:00",
    "TimeDimensionEnd": "2020-12-31T00:00:00+01:00",
}


def _config():
    path = Path(__file__).parents[2] / "src/tooluniverse/data/who_gho_tools.json"
    for item in json.loads(path.read_text()):
        if item["name"] == "WHOGHO_get_indicator_data":
            return item
    raise AssertionError("WHOGHO_get_indicator_data not in who_gho_tools.json")


@pytest.fixture
def gho(monkeypatch):
    """A fake GHO OData service that applies $select, and records the call."""
    sent = {}

    def request(session, method, url, **kwargs):
        params = dict(kwargs.get("params") or {})
        sent.clear()
        sent.update(params)
        select = params.get("$select")
        if select in (None, "*"):
            rows = [dict(_FULL_ROW)]
        else:
            columns = [c.strip() for c in str(select).split(",")]
            rows = [{c: _FULL_ROW[c] for c in columns}]
        response = Mock(status_code=200, text="")
        # `fields.echo_request_url` echoes the resolved URL the way requests
        # reports it, so the fake has to resolve it too.
        response.url = f"{url}?{urlencode(params)}"
        response.json.return_value = {"@odata.count": 588, "value": rows}
        return response

    monkeypatch.setattr("tooluniverse.base_rest_tool.request_with_retry", request)
    return sent


def test_rows_drop_the_columns_that_are_the_same_in_every_row(gho):
    result = BaseRESTTool(_config()).run(
        {"indicator_code": "WHOSIS_000001", "filter": "TimeDim eq 2020", "top": 50}
    )

    assert gho["$select"] == DEFAULT_SELECT
    row = result["data"]["value"][0]

    # The 15 columns that held one value for the whole answer are gone from
    # the row...
    for column in (
        "IndicatorCode",
        "Date",
        "TimeDimType",
        "TimeDimensionBegin",
        "TimeDimensionEnd",
        "TimeDimensionValue",
        "Comments",
        "DataSourceDim",
        "DataSourceDimType",
        "Dim2",
        "Dim2Type",
        "Dim3",
        "Dim3Type",
        "Id",
        "ParentLocationCode",
    ):
        assert column not in row, f"{column} is still repeated on every row"

    # ...and the ones that carry the observation are still there.
    assert row["SpatialDim"] == "AFG"
    assert row["ParentLocation"] == "Eastern Mediterranean"
    assert row["TimeDim"] == 2020
    assert row["Dim1"] == "SEX_BTSX"
    assert row["Dim1Type"] == "SEX"
    assert row["NumericValue"] == 60.9
    assert row["Low"] == 58.3 and row["High"] == 63.6
    assert row["Value"] == "60.9 [58.3-63.6]"


def test_the_indicator_the_rows_belong_to_is_still_in_the_envelope(gho):
    result = BaseRESTTool(_config()).run(
        {"indicator_code": "WHOSIS_000001", "filter": "TimeDim eq 2020", "top": 50}
    )

    # IndicatorCode left the rows, so a caller must still be able to say which
    # indicator the answer is about: the echoed request URL names it once.
    assert "IndicatorCode" not in result["data"]["value"][0]
    assert urlparse(result["url"]).path.endswith("/WHOSIS_000001")


def test_a_caller_can_ask_for_every_column_back(gho):
    result = BaseRESTTool(_config()).run(
        {"indicator_code": "WHOSIS_000001", "top": 50, "select": "*"}
    )

    assert gho["$select"] == "*"
    row = result["data"]["value"][0]
    assert row["IndicatorCode"] == "WHOSIS_000001"
    assert row["Id"] == 5638229
    assert row["TimeDimensionBegin"] == "2020-01-01T00:00:00+01:00"


def test_a_caller_can_name_their_own_columns(gho):
    result = BaseRESTTool(_config()).run(
        {
            "indicator_code": "WHOSIS_000001",
            "top": 50,
            "select": "SpatialDim,TimeDim,NumericValue",
        }
    )

    assert gho["$select"] == "SpatialDim,TimeDim,NumericValue"
    assert set(result["data"]["value"][0]) == {
        "SpatialDim",
        "TimeDim",
        "NumericValue",
    }


def test_select_is_documented_as_a_parameter():
    config = _config()
    assert config["fields"]["param_mapping"]["select"] == "$select"
    select = config["parameter"]["properties"]["select"]
    assert DEFAULT_SELECT in select["description"]
    # The echoed request URL is how a caller learns the projection, so the
    # default must also be the one the config sends.
    assert config["fields"]["params"]["$select"] == DEFAULT_SELECT


def test_every_default_column_is_declared_in_the_return_schema():
    config = _config()
    declared = config["return_schema"]["oneOf"][0]["properties"]["value"]["items"][
        "properties"
    ]
    for column in DEFAULT_SELECT.split(","):
        assert column in declared, f"{column} is returned but not declared"


def test_fields_that_only_select_returns_say_so_in_the_return_schema():
    config = _config()
    declared = config["return_schema"]["oneOf"][0]["properties"]["value"]["items"][
        "properties"
    ]
    for column in declared:
        if column in DEFAULT_SELECT.split(","):
            continue
        assert "select" in declared[column].get("description", ""), (
            f"{column} is no longer returned by default but its declaration "
            "does not say so"
        )
