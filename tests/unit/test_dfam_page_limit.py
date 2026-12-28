"""Regression tests for Dfam's real page-size support."""

from unittest.mock import Mock

import pytest

from tooluniverse.dfam_tool import DfamTool

pytestmark = pytest.mark.unit


def _tool():
    return DfamTool(
        {"name": "Dfam_search_families", "fields": {"endpoint": "search_families"}}
    )


def test_limit_above_old_cap_is_forwarded(monkeypatch):
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "total_count": 30_646,
        "results": [{"accession": f"DF{index}"} for index in range(101)],
    }
    requested = {}

    def get(url, params, timeout):
        requested.update({"url": url, "params": params, "timeout": timeout})
        return response

    monkeypatch.setattr("tooluniverse.dfam_tool.requests.get", get)
    result = _tool().run({"limit": 101, "offset": 101})

    assert requested["params"]["limit"] == 101
    assert requested["params"]["start"] == 101
    assert result["metadata"]["returned"] == 101
    assert result["metadata"]["total_count"] == 30_646
    assert result["metadata"]["next_offset"] == 202
    assert result["metadata"]["total_is_exact"] is True


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"limit": 0}, "limit must be"),
        ({"limit": 1001}, "limit must be"),
        ({"limit": True}, "limit must be"),
        ({"offset": -1}, "offset must be"),
        ({"offset": 1.5}, "offset must be"),
    ],
)
def test_invalid_pagination_is_explicit(arguments, message):
    result = _tool().run(arguments)
    assert result["status"] == "error"
    assert message in result["error"]


# total_count that Dfam gave for clade 9606 on 2026-12-28, by clade_relatives.
HUMAN = {None: 52, "ancestors": 1403, "descendants": 52, "both": 1403}


def _human(monkeypatch, body=None, **arguments):
    sent = []

    def get(url, params=None, timeout=None):
        sent.append(params)
        response = Mock()
        response.json.return_value = body or {
            "total_count": HUMAN[params.get("clade_relatives")],
            "results": [{"accession": "DF000000002", "name": "AluY"}],
        }
        return response

    monkeypatch.setattr("tooluniverse.dfam_tool.requests.get", get)
    return _tool().run({"clade": "9606", **arguments}), sent


@pytest.mark.parametrize(
    "arguments,total",
    [
        ({}, 1403),
        ({"clade_relatives": None}, 1403),
        ({"clade_relatives": "both"}, 1403),
        ({"clade_relatives": "none"}, 52),
    ],
)
def test_a_clade_includes_the_families_it_inherited(monkeypatch, arguments, total):
    """AluY and MIR arose before human, and were left out of the human families."""
    result, _ = _human(monkeypatch, **arguments)
    assert result["metadata"]["total_count"] == total
    assert result["metadata"]["clade_relatives"] == (
        arguments.get("clade_relatives") or "ancestors"
    )


def test_an_unknown_clade_relatives_is_refused_because_dfam_ignores_it(monkeypatch):
    result, sent = _human(monkeypatch, clade_relatives="parents")
    assert result["status"] == "error" and "ancestors" in result["error"]
    assert sent == []


def test_an_answer_without_a_family_list_is_an_error(monkeypatch):
    result, _ = _human(monkeypatch, body={"message": "maintenance"})
    assert result["status"] == "error"


def test_a_name_that_dfam_did_not_check_is_not_called_unknown(monkeypatch):
    result, _ = _human(monkeypatch, body={"message": "maintenance"}, clade="Primates")
    assert result["status"] == "error" and "did not say" in result["error"]
