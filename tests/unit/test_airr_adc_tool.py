"""Unit tests for the AIRR Data Commons (ADC) tool.

All network access is mocked; no live HTTP is performed.
"""

from unittest.mock import MagicMock

import pytest
import requests

from tooluniverse.airr_adc_tool import AIRRDataCommonsTool

pytestmark = pytest.mark.unit


def _tool(operation):
    return AIRRDataCommonsTool(
        {
            "name": f"AIRR_{operation}",
            "type": "AIRRDataCommonsTool",
            "fields": {"operation": operation},
        }
    )


def _resp(status_code=200, json_data=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = ""
    resp.json.return_value = json_data if json_data is not None else {}
    return resp


def test_search_repertoires_builds_and_filter_and_unwraps():
    tool = _tool("search_repertoires")
    captured = {}

    def fake_post(url, json=None, timeout=None):
        captured["url"] = url
        captured["body"] = json
        return _resp(json_data={"Info": {}, "Repertoire": [{"repertoire_id": "2"}]})

    tool.session.post = fake_post
    out = tool.run({"species": "Homo sapiens", "disease": "COVID-19", "size": 5})

    assert out["status"] == "success"
    assert out["data"] == [{"repertoire_id": "2"}]
    assert out["metadata"]["returned"] == 1
    # Default repository is iReceptor Public Archive.
    assert captured["url"] == "https://ipa1.ireceptor.org/airr/v1/repertoire"
    # Two convenience filters -> an AND combination.
    assert captured["body"]["filters"]["op"] == "and"
    fields = {
        c["content"]["field"] for c in captured["body"]["filters"]["content"]
    }
    assert "subject.species.label" in fields
    assert "subject.diagnosis.disease_diagnosis.label" in fields
    assert captured["body"]["size"] == 5


def test_raw_filters_override_convenience():
    tool = _tool("search_repertoires")
    captured = {}
    raw = {"op": "=", "content": {"field": "subject.sex", "value": "male"}}

    def fake_post(url, json=None, timeout=None):
        captured["body"] = json
        return _resp(json_data={"Repertoire": []})

    tool.session.post = fake_post
    tool.run({"species": "Homo sapiens", "filters": raw})
    assert captured["body"]["filters"] == raw


def test_search_rearrangements_requires_a_filter():
    tool = _tool("search_rearrangements")
    # No network call should happen; guard returns before POST.
    tool.session.post = MagicMock(
        side_effect=AssertionError("should not POST")
    )
    out = tool.run({"repository": "vdjserver"})
    assert out["status"] == "error"
    assert "at least one filter" in out["error"]


def test_search_rearrangements_single_filter_not_anded():
    tool = _tool("search_rearrangements")
    captured = {}

    def fake_post(url, json=None, timeout=None):
        captured["body"] = json
        return _resp(json_data={"Rearrangement": [{"junction_aa": "CASS"}]})

    tool.session.post = fake_post
    out = tool.run({"repertoire_id": "abc", "size": 3})
    assert out["status"] == "success"
    # Single clause stays a bare equality filter (no AND wrapper).
    assert captured["body"]["filters"]["op"] == "="
    assert captured["body"]["filters"]["content"]["field"] == "repertoire_id"


def test_count_repertoires_requires_facet():
    tool = _tool("count_repertoires")
    tool.session.post = MagicMock(side_effect=AssertionError("should not POST"))
    out = tool.run({"species": "Homo sapiens"})
    assert out["status"] == "error"
    assert "facet" in out["error"].lower()


def test_count_repertoires_unwraps_facet():
    tool = _tool("count_repertoires")

    def fake_post(url, json=None, timeout=None):
        assert json["facets"] == "study.study_id"
        return _resp(
            json_data={"Facet": [{"study.study_id": "PRJNA1", "count": 7}]}
        )

    tool.session.post = fake_post
    out = tool.run({"facet": "study.study_id"})
    assert out["status"] == "success"
    assert out["data"][0]["count"] == 7
    assert out["metadata"]["groups"] == 1


def test_unknown_repository_is_an_error():
    tool = _tool("get_service_info")
    out = tool.run({"repository": "nope"})
    assert out["status"] == "error"
    assert "Unknown repository" in out["error"]


def test_http_error_is_returned_not_raised():
    tool = _tool("search_repertoires")

    def fake_post(url, json=None, timeout=None):
        return _resp(status_code=500)

    tool.session.post = fake_post
    out = tool.run({"species": "Homo sapiens"})
    assert out["status"] == "error"
    assert "HTTP 500" in out["error"]


def test_timeout_is_returned_not_raised():
    tool = _tool("search_repertoires")

    def fake_post(url, json=None, timeout=None):
        raise requests.exceptions.Timeout()

    tool.session.post = fake_post
    out = tool.run({"species": "Homo sapiens"})
    assert out["status"] == "error"
    assert "timed out" in out["error"].lower()


def test_get_service_info_uses_get():
    tool = _tool("get_service_info")

    def fake_get(url, timeout=None):
        assert url == "https://vdjserver.org/airr/v1/info"
        return _resp(json_data={"title": "VDJServer", "api": {"version": "1.2.0"}})

    tool.session.get = fake_get
    out = tool.run({"repository": "vdjserver"})
    assert out["status"] == "success"
    assert out["data"]["title"] == "VDJServer"
