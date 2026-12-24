"""Data.CDC.gov retired the endpoint cdc_data_get_dataset asked for.

Socrata answers /api/views/{id}/rows.json with HTTP 410 and
{"code": "feature_deprecated", "deprecatedAt": 1791331200, ...}, so the tool returned
"Request failed: 410 Client Error: Gone" for every dataset (checked live on 2026-12-23).
/resource/{id}.json answers the same dataset with its rows and is what cdc_data_aggregate,
and the SoQL clauses this tool already sends, use.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

TOOLS = {
    tool["name"]: tool
    for tool in json.loads(
        (
            Path(__file__).resolve().parents[2] / "src/tooluniverse/data/cdc_tools.json"
        ).read_text(encoding="utf-8")
    )
}


def test_the_dataset_tool_asks_the_endpoint_that_answers():
    assert (
        TOOLS["cdc_data_get_dataset"]["fields"]["endpoint"]
        == "/resource/{dataset_id}.json"
    )


def test_no_cdc_tool_asks_the_retired_endpoint():
    for name, tool in TOOLS.items():
        assert "/api/views/{dataset_id}/rows.json" != tool.get("fields", {}).get(
            "endpoint"
        ), name


def test_the_answer_is_described_as_the_records_it_now_is():
    success = TOOLS["cdc_data_get_dataset"]["return_schema"]["oneOf"][0]
    assert success["properties"]["data"]["type"] == "array"
    assert "meta" not in success["properties"], "the rows.json envelope is gone"


def test_the_description_says_which_field_names_a_filter_uses():
    description = TOOLS["cdc_data_get_dataset"]["description"]
    assert "API field names" in description
    # cdc_data_aggregate's clauses take those same names, and it no longer calls this one legacy.
    assert "legacy" not in TOOLS["cdc_data_aggregate"]["description"]


def test_the_rows_come_back_as_records(monkeypatch):
    from tooluniverse.cdc_tool import CDCRESTTool

    rows = [{"event": "Hepatitis A", "year": "2011", "rate": "0.4"}]
    asked = {}

    class Answer:
        status_code = 200

        @staticmethod
        def raise_for_status():
            return None

        @staticmethod
        def json():
            return rows

    def get(url, **kwargs):
        asked["url"] = url
        return Answer()

    monkeypatch.setattr("tooluniverse.cdc_tool.requests.get", get)
    tool = CDCRESTTool(TOOLS["cdc_data_get_dataset"])
    result = tool.run(
        {"dataset_id": "jkcx-ndu8", "limit": 2, "where_clause": "year = '2011'"}
    )
    assert result["status"] == "success"
    assert result["data"] == rows
    assert "/resource/jkcx-ndu8.json" in asked["url"]
    assert "%24where" in asked["url"] or "$where" in asked["url"]
