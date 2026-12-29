"""ImmPort's disease, assay and research-focus filters must reach ImmPort.

They used to be applied in the wrapper over the first ``limit * 3`` raw hits of
the keyword search, which left ``total_matches`` counting the keyword search
rather than the filtered studies. Measured live on 2026-12-29:
``ImmPort_search_studies(query="influenza", assay_method="ELISPOT")`` answered
``"total_matches": 507`` beside three studies, where ImmPort's own answer for
``assayMethod=ELISPOT`` is 46.

ImmPort filters on all three itself -- ``conditionOrDisease``, ``assayMethod``
and ``researchFocus`` -- and lists the values it accepts in the search
response's Elasticsearch aggregations.
"""

from typing import Any

import pytest

from tooluniverse.immport_tool import ImmPortTool

pytestmark = pytest.mark.unit

_AGGREGATIONS = {
    "hits": {"total": {"value": 507}, "hits": []},
    "aggregations": {
        "assay_method": {
            "buckets": [
                {"key": "ELISPOT", "doc_count": 46},
                {"key": "ELISA", "doc_count": 200},
            ]
        },
        "condition_or_disease": {
            "buckets": [
                {"key": "influenza", "doc_count": 345},
                {"key": "swine influenza", "doc_count": 26},
            ]
        },
        "research_focus": {"buckets": [{"key": "Vaccine Response"}]},
    },
}

_FILTERED_PAGE = {
    "hits": {
        "total": {"value": 46},
        "hits": [
            {"_source": {"study_accession": "SDY1", "assay_method": ["ELISPOT"]}},
            {"_source": {"study_accession": "SDY2", "assay_method": ["ELISPOT"]}},
        ],
    }
}


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self._payload


def _patched(monkeypatch):
    """Record every request; answer the facet probe and then the page."""
    calls: list[dict[str, Any]] = []

    def fake_get(url: str, **kwargs: Any) -> _Response:
        params = kwargs.get("params") or {}
        calls.append(dict(params))
        if params.get("pageSize") == 0:
            return _Response(_AGGREGATIONS)
        return _Response(_FILTERED_PAGE)

    monkeypatch.setattr("tooluniverse.immport_tool.requests.get", fake_get)
    return calls


def _tool() -> ImmPortTool:
    return ImmPortTool({"fields": {"operation": "search_studies"}})


def test_assay_filter_is_sent_and_total_counts_the_filtered_set(monkeypatch) -> None:
    calls = _patched(monkeypatch)

    result = _tool().run(
        {"query": "influenza", "assay_method": "ELISPOT", "limit": 10}
    )

    page = calls[-1]
    assert page.get("assayMethod") == ["ELISPOT"], (
        "the assay filter never reached ImmPort; it was applied in the wrapper "
        f"instead. Request parameters: {sorted(page)}"
    )
    assert page["pageSize"] == 10, "the page must not be over-fetched for filtering"
    assert result["metadata"]["total_matches"] == 46
    assert result["metadata"]["filter_scope"] == "service_side"


def test_a_substring_filter_sends_every_value_it_matches(monkeypatch) -> None:
    calls = _patched(monkeypatch)

    _tool().run({"query": "influenza", "condition_or_disease": "influenza"})

    assert calls[-1].get("conditionOrDisease") == ["influenza", "swine influenza"]


def test_a_filter_value_ImmPort_does_not_know_is_not_zero_studies(
    monkeypatch,
) -> None:
    _patched(monkeypatch)

    result = _tool().run({"query": "influenza", "assay_method": "Nonexistent Assay"})

    assert result["status"] == "error"
    assert result["parameter"] == "assay_method"
    assert "ELISPOT" in result["available_values"]
