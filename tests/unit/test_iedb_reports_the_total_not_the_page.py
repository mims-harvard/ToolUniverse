"""An IEDB search must say how many records matched, not how many it returned.

The IEDB Query API is PostgREST, which counts the whole result set only when
asked with ``Prefer: count=exact`` and then reports it in ``Content-Range``.
The wrapper never asked, so it could report nothing but the length of the page
it was handed: measured live on 2026-12-29,
``iedb_search_tcell_assays(sequence="GILGFVFTL", limit=3)`` answered
``"count": 3`` for a result set of 671, and ``iedb_search_epitopes`` ten
epitopes out of 2,935,378.

An omitted ``limit`` sent no limit at all, so PostgREST's own 10,000-row
ceiling applied instead of the default the tool's schema declares.
"""

from typing import Any

import pytest

from tooluniverse.iedb_tool import IEDBTool

pytestmark = pytest.mark.unit


class _Response:
    def __init__(self, rows, content_range):
        self._rows = rows
        self.status_code = 206
        self.url = "https://query-api.iedb.org/tcell_search"
        self.text = ""
        self.headers = {"Content-Range": content_range}

    def json(self):
        return self._rows


def _tool() -> IEDBTool:
    return IEDBTool(
        {
            "name": "iedb_search_tcell_assays",
            "parameter": {"properties": {"limit": {"default": 10}}},
            "fields": {"endpoint": "/tcell_search"},
        }
    )


def _patched(monkeypatch, rows, content_range):
    captured: dict[str, Any] = {}

    def fake_request(session, method, url, **kwargs):
        captured.update(kwargs)
        captured["url"] = url
        return _Response(rows, content_range)

    monkeypatch.setattr("tooluniverse.iedb_tool.request_with_retry", fake_request)
    return captured


def test_the_exact_total_is_requested_and_reported(monkeypatch) -> None:
    captured = _patched(monkeypatch, [{"tcell_id": i} for i in range(3)], "0-2/671")

    result = _tool().run({"limit": 3})

    headers = captured.get("headers") or {}
    assert headers.get("Prefer") == "count=exact", (
        "PostgREST was not asked to count the result set, so no total can be "
        f"reported. Headers sent: {headers}"
    )
    assert result["count"] == 3
    assert result["total_matches"] == 671
    assert result["total_matches_is_exact"] is True
    assert result["has_more"] is True
    assert result["next_offset"] == 3
    assert result["result_set_complete"] is False


def test_an_omitted_limit_uses_the_declared_default(monkeypatch) -> None:
    captured = _patched(monkeypatch, [], "*/0")

    _tool().run({})

    assert (captured.get("params") or {}).get("limit") == 10, (
        "no limit reached the service, so PostgREST applied its own ceiling "
        "instead of the default the schema declares"
    )


def test_a_complete_result_set_says_so(monkeypatch) -> None:
    _patched(monkeypatch, [{"tcell_id": 1}, {"tcell_id": 2}], "0-1/2")

    result = _tool().run({"limit": 10})

    assert result["total_matches"] == 2
    assert result["has_more"] is False
    assert result["next_offset"] is None
    assert result["result_set_complete"] is True


def test_an_uncounted_response_is_not_reported_as_a_total(monkeypatch) -> None:
    _patched(monkeypatch, [{"tcell_id": 1}], "0-0/*")

    result = _tool().run({"limit": 1})

    assert result["total_matches"] is None
    assert result["total_matches_is_exact"] is False
    assert result["has_more"] is None
