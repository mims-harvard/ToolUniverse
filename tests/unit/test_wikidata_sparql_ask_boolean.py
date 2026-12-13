"""Regression guard: Wikidata_SPARQL_query must surface ASK query results.

A SPARQL ASK query answers with a boolean, not a result set -- the raw
endpoint returns ``{"head": {}, "boolean": true}``. The wrapper read only
``results.bindings`` and so returned ``[]`` for every ASK query, reporting
success with the answer thrown away: a definite ``true`` was then
indistinguishable from a SELECT that matched nothing.

Measured against the live endpoint, ``ASK { wd:Q42 wdt:P31 wd:Q5 }`` (is
Douglas Adams a human?) answers ``true``; before the fix the tool returned
``[]``. This test pins the fix with the exact raw shapes the endpoint sends.
"""

import pytest

from tooluniverse.wikidata_sparql_tool import WikidataSPARQLTool

pytestmark = pytest.mark.unit


class _FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload
        self.headers = {"content-type": "application/sparql-results+json"}
        self.text = ""

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def _tool():
    return WikidataSPARQLTool({"name": "Wikidata_SPARQL_query"})


def test_ask_true_is_surfaced(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.wikidata_sparql_tool.requests.get",
        lambda url, **kw: _FakeResponse({"head": {}, "boolean": True}),
    )
    result = _tool().run({"sparql": "ASK { wd:Q42 wdt:P31 wd:Q5 }"})
    # Before the fix this was [] -- a true answer reported as an empty result.
    assert result == {"boolean": True}


def test_ask_false_is_surfaced(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.wikidata_sparql_tool.requests.get",
        lambda url, **kw: _FakeResponse({"head": {}, "boolean": False}),
    )
    result = _tool().run({"sparql": "ASK { wd:Q42 wdt:P31 wd:Q146 }"})
    assert result == {"boolean": False}


def test_select_rows_still_flat(monkeypatch):
    """The ASK branch must not change SELECT normalisation."""
    monkeypatch.setattr(
        "tooluniverse.wikidata_sparql_tool.requests.get",
        lambda url, **kw: _FakeResponse(
            {"results": {"bindings": [{"item": {"value": "Zea mays"}}]}}
        ),
    )
    result = _tool().run({"sparql": "SELECT ?item WHERE { wd:Q11575 wdt:P225 ?item }"})
    assert result == [{"item": "Zea mays"}]
