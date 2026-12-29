"""DSLD search reached only the first page, and called an empty search a failure.

`NIHDSLD_search_products` sent only `size`, never DSLD's `from`, so of the
77,597 products matching "vitamin d" (the service's own stats.count, reported
in the metadata) no caller could reach past the first 100 -- and nothing in the
answer said the list was one page. A query with no match came back as
``{"status": "error"}``, although DSLD answers it HTTP 200 with ``hits: []``
and ``count: 0``: a real, empty answer.

Verified live 2026-12-29:
  size=2            -> ids 20581, 35161
  size=2&from=2     -> ids 55706, 55705
  from+size > 10000 -> HTTP 400 "Result window is too large"
"""

import json

import pytest

from tooluniverse.nih_dsld_tool import NIHDSLDTool


class _Response:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _tool():
    return NIHDSLDTool(
        {
            "name": "NIHDSLD_search_products",
            "type": "NIHDSLDTool",
            "fields": {"operation": "search_products"},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _hit(product_id):
    return {
        "_id": product_id,
        "_source": {
            "fullName": f"Product {product_id}",
            "brandName": "Brand",
            "productType": {"langualCodeDescription": "Vitamin"},
            "physicalState": {"langualCodeDescription": "Tablet or Pill"},
            "netContents": [{"display": "60 Tablet(s)"}],
            "offMarket": False,
        },
    }


@pytest.fixture
def captured(monkeypatch):
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append({"url": url, "params": params})
        return _Response(
            {
                "hits": [_hit("55706"), _hit("55705")],
                "stats": {"count": 77597},
            }
        )

    monkeypatch.setattr("tooluniverse.nih_dsld_tool.requests.get", fake_get)
    return calls


def test_offset_is_sent_to_dsld_as_from(captured):
    result = _tool().run({"query": "vitamin d", "limit": 2, "offset": 2})
    assert result["status"] == "success"
    assert captured[0]["params"] == {"q": "vitamin d", "size": 2, "from": 2}


def test_page_discloses_the_whole_match_count_and_the_next_offset(captured):
    meta = _tool().run({"query": "vitamin d", "limit": 2})["metadata"]
    assert meta["total_matching"] == 77597
    assert meta["returned"] == 2
    assert meta["has_more"] is True
    assert meta["next_offset"] == 2
    assert meta["result_set_complete"] is False
    # 77,597 matches but only 10,000 are reachable: say so rather than let a
    # caller page for ever.
    assert meta["max_reachable"] == 10000
    assert "window_note" in meta


def test_a_search_with_no_match_is_a_successful_empty_answer(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.nih_dsld_tool.requests.get",
        lambda url, params=None, timeout=None: _Response(
            {"hits": [], "stats": {"count": 0}}
        ),
    )
    result = _tool().run({"query": "zzqqxynotathing"})
    assert result["status"] == "success"
    assert result["data"] == []
    assert result["metadata"]["total_matching"] == 0
    assert result["metadata"]["result_set_complete"] is True


def test_paging_past_the_result_window_is_refused_before_the_request(monkeypatch):
    def fail(*args, **kwargs):  # pragma: no cover - must not be reached
        raise AssertionError("should not call DSLD past its result window")

    monkeypatch.setattr("tooluniverse.nih_dsld_tool.requests.get", fail)
    result = _tool().run({"query": "vitamin d", "limit": 5, "offset": 9999})
    assert result["status"] == "error"
    assert "10000" in json.dumps(result)
