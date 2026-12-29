"""A real country must not read as "no sequenced genomes" in Pathoplexus.

Pathoplexus is served by LAPIS, which matches a metadata filter value exactly,
case included. Measured live on 2026-12-29: for west-nile,
``geoLocCountry='USA'`` answers 19,153 sequences, while ``'usa'`` and
``'United States'`` each answer ``{"count": 0}`` with ``status: success`` --
the same answer as a country Pathoplexus genuinely holds nothing for. The
sibling CoV-Spectrum tool already corrects the spelling against the values the
dataset holds; these tools did not.
"""

import json

import pytest

pytestmark = pytest.mark.unit

from tooluniverse import pathoplexus_tool


class _Response:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise AssertionError(f"unexpected status {self.status_code}")


COUNTRIES = (("USA", 19153), ("Italy", 1574), ("Côte d'Ivoire", 12))


@pytest.fixture(autouse=True)
def _clear_cache():
    # getattr so the assertions, not the fixture, are what fails when the
    # wrapper does not canonicalise filter values at all.
    cache = getattr(pathoplexus_tool._PathoplexusBase, "_FIELD_VALUES", {})
    cache.clear()
    yield
    cache.clear()


def _lapis(monkeypatch, values=COUNTRIES, field="geoLocCountry"):
    """Answer the value enumeration, and record the params of the real query."""
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        asked = (params or {}).get("fields")
        if asked == field and len(params) == 1:
            return _Response(
                {"data": [{field: value, "count": count} for value, count in values]}
            )
        seen["url"] = url
        seen["params"] = params
        return _Response({"data": [{"count": 19153}]})

    monkeypatch.setattr(pathoplexus_tool.requests, "get", fake_get)
    return seen


def _count_tool():
    return pathoplexus_tool.PathoplexusCountTool(
        {"name": "t", "type": "PathoplexusCountTool", "fields": {}}
    )


def test_a_country_in_the_wrong_case_still_counts_its_genomes(monkeypatch):
    """A country in the wrong case still counts its genomes."""
    seen = _lapis(monkeypatch)
    result = _count_tool().run({"organism": "west-nile", "country": "usa"})
    assert result["status"] == "success"
    assert seen["params"]["geoLocCountry"] == "USA"
    assert result["metadata"]["filters"]["geoLocCountry_as_given"] == "usa"


def test_an_accent_is_not_required_to_name_a_country(monkeypatch):
    """An accent is not required to name a country."""
    seen = _lapis(monkeypatch)
    result = _count_tool().run({"organism": "west-nile", "country": "cote d'ivoire"})
    assert result["status"] == "success"
    assert seen["params"]["geoLocCountry"] == "Côte d'Ivoire"


def test_a_country_the_organism_does_not_hold_is_an_error(monkeypatch):
    """A country the organism does not hold is an error, not a zero count."""
    seen = _lapis(monkeypatch)
    result = _count_tool().run({"organism": "west-nile", "country": "United States"})
    assert result["status"] == "error"
    assert result["parameter"] == "country"
    assert "United States" in result["error"]
    assert "params" not in seen, (
        "no count should be run for a value that matches nothing"
    )


def test_a_lineage_in_the_wrong_case_still_counts_its_genomes(monkeypatch):
    """A lineage in the wrong case still counts its genomes.

    LAPIS matches ``lineage`` exactly too: for west-nile, '1A' answers 23,982
    and '1a' answers 0.
    """
    seen = _lapis(monkeypatch, values=(("1A", 23982), ("2", 5286)), field="lineage")
    result = _count_tool().run({"organism": "west-nile", "lineage": "1a"})
    assert result["status"] == "success"
    assert seen["params"]["lineage"] == "1A"


def test_the_values_are_enumerated_per_organism(monkeypatch):
    """The enumeration is cached per organism: countries differ between them."""
    asked = []

    def fake_get(url, params=None, headers=None, timeout=None):
        if (params or {}).get("fields") == "geoLocCountry" and len(params) == 1:
            asked.append(url)
            return _Response({"data": [{"geoLocCountry": "USA", "count": 1}]})
        return _Response({"data": [{"count": 1}]})

    monkeypatch.setattr(pathoplexus_tool.requests, "get", fake_get)
    tool = _count_tool()
    tool.run({"organism": "west-nile", "country": "usa"})
    tool.run({"organism": "mpox", "country": "usa"})
    tool.run({"organism": "west-nile", "country": "usa"})
    assert len(asked) == 2, "one enumeration per organism, then cached"
    assert any("west-nile" in url for url in asked)
    assert any("mpox" in url for url in asked)


def test_an_unreachable_enumeration_does_not_refuse_the_request(monkeypatch):
    """An organism without the field keeps working: the value is sent unchanged."""
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        if (params or {}).get("fields") == "lineage" and len(params) == 1:
            return _Response({"error": {"detail": "Unknown field: 'lineage'"}}, 400)
        seen["params"] = params
        return _Response({"data": [{"count": 0}]})

    monkeypatch.setattr(pathoplexus_tool.requests, "get", fake_get)
    result = _count_tool().run({"organism": "cchf", "lineage": "1A"})
    assert result["status"] == "success"
    assert seen["params"]["lineage"] == "1A"
