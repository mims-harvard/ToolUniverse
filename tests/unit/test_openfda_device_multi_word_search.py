"""A device name of several words must be searched as a whole.

openFDA joins unquoted words with OR and applies a field prefix to the first
word only. `device.generic_name:insulin pump` therefore matched 6,898,719 MAUDE
reports on 2026-12-25 (every report with "pump" anywhere) instead of the
2,067,156 whose generic name holds both words, and the first PMA record for
"drug eluting stent" was a urethral stent.
"""

import pytest
import requests

from tooluniverse.openfda_device_tool import OpenFDADeviceTool, _words_query

pytestmark = pytest.mark.unit


class _Response:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)

    def json(self):
        return self.payload


NO_MATCH = _Response({"error": {"code": "NOT_FOUND", "message": "No matches"}}, 404)


def _run(monkeypatch, operation, arguments, *responses):
    calls, queue = [], list(responses)

    def get(url, params=None, timeout=None):
        calls.append(params)
        return queue.pop(0)

    monkeypatch.setattr(requests, "get", get)
    tool = OpenFDADeviceTool({"name": "t", "fields": {"operation": operation}})
    return tool.run(arguments), calls


def _hits(total, *records):
    return _Response({"meta": {"results": {"total": total}}, "results": list(records)})


@pytest.mark.parametrize(
    "operation, argument, expected",
    [
        ("search_recalls", "query", "insulin AND pump"),
        ("search_udi", "query", "insulin AND pump"),
        (
            "search_adverse_events",
            "device_name",
            "device.generic_name:(insulin AND pump)"
            " OR device.brand_name:(insulin AND pump)",
        ),
        ("get_classification", "device_name", "device_name:(insulin AND pump)"),
        ("search_510k", "device_name", "device_name:(insulin AND pump)"),
        (
            "search_pma",
            "device_name",
            "trade_name:(insulin AND pump) OR generic_name:(insulin AND pump)",
        ),
    ],
)
def test_all_words_are_required_and_bound_to_the_field(
    monkeypatch, operation, argument, expected
):
    result, calls = _run(
        monkeypatch, operation, {argument: "insulin pump"}, _hits(1, {})
    )
    assert calls[0]["search"] == expected
    assert result["metadata"]["search"] == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("x-ray tube", '"x-ray" AND tube'),
        ('5" catheter (coronary)', "5 AND catheter AND coronary"),
        ('"insulin pump" Medtronic', '"insulin pump" AND Medtronic'),
        ("DRILL AND TAP", 'DRILL AND "AND" AND TAP'),
        ("recalling_firm:Medtronic", "recalling_firm:Medtronic"),
        ("pump OR syringe", "pump OR syringe"),
        ("ratio 3:1", "ratio AND 3 AND 1"),
    ],
)
def test_punctuation_and_query_syntax(text, expected):
    assert _words_query(text, []) == expected


def test_plural_is_retried_as_singular_only_when_nothing_matched(monkeypatch):
    result, calls = _run(
        monkeypatch,
        "get_classification",
        {"device_name": "infusion pumps"},
        NO_MATCH,
        _hits(35, {"device_name": "Pump, Infusion"}),
    )
    assert calls[1]["search"] == "device_name:(infusion AND (pumps OR pump))"
    assert result["metadata"]["search"] == calls[1]["search"]
    assert result["metadata"]["total_matching"] == 35


def test_no_match_is_an_empty_answer(monkeypatch):
    result, _ = _run(monkeypatch, "search_recalls", {"query": "zzqx"}, NO_MATCH)
    assert result["status"] == "success"
    assert result["data"] == []
    assert result["metadata"]["total_matching"] == 0
    assert "no device recalls" in result["metadata"]["no_match_note"]


def test_another_404_stays_an_error(monkeypatch):
    result, _ = _run(
        monkeypatch, "search_recalls", {"query": "pump"}, _Response({}, 404)
    )
    assert result == {"status": "error", "error": "openFDA returned HTTP 404"}


def test_text_without_a_word_is_refused(monkeypatch):
    result, calls = _run(monkeypatch, "search_recalls", {"query": "--"})
    assert result["status"] == "error" and not calls


def test_paging_and_newest_first(monkeypatch):
    result, calls = _run(
        monkeypatch,
        "search_510k",
        {"device_name": "stent", "limit": 1, "offset": 2, "newest_first": True},
        _hits(9, {}),
    )
    assert calls[0]["skip"] == 2
    assert calls[0]["sort"] == "decision_date:desc"
    assert result["metadata"]["has_more"] is True
    assert result["metadata"]["next_offset"] == 3


def test_long_lot_lists_are_cut_and_say_so(monkeypatch):
    record = {"code_info": "L" * 9000}
    result, _ = _run(monkeypatch, "search_recalls", {"query": "x"}, _hits(1, record))
    row = result["data"][0]
    assert len(row["code_info"]) == 4000
    assert row["code_info_length"] == 9000 and row["code_info_truncated"] is True
    result, _ = _run(
        monkeypatch,
        "search_recalls",
        {"query": "x", "code_info_characters": 0},
        _hits(1, record),
    )
    assert result["data"][0]["code_info"] == record["code_info"]
    assert result["data"][0]["code_info_truncated"] is False


def test_past_the_last_page_keeps_the_total_and_the_search(monkeypatch):
    """The singular must not be paged through when the plural had matches."""
    result, calls = _run(
        monkeypatch,
        "search_recalls",
        {"query": "infusion pumps", "offset": 40},
        NO_MATCH,
        _hits(30, {}),
    )
    assert [call["search"] for call in calls] == ["infusion AND pumps"] * 2
    assert result["data"] == []
    assert result["metadata"]["total_matching"] == 30
    assert result["metadata"]["has_more"] is False
    assert "past the last of the 30" in result["metadata"]["past_end_note"]


def test_the_paging_limit_is_said_and_not_looped_on(monkeypatch):
    result, _ = _run(
        monkeypatch,
        "search_recalls",
        {"query": "pump", "offset": 25000, "limit": 1},
        _hits(90000, {}),
    )
    assert result["metadata"]["has_more"] is True
    assert "next_offset" not in result["metadata"]
    assert "25000" in result["metadata"]["paging_limit_note"]
