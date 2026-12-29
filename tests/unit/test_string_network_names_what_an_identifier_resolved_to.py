"""STRING must say what each submitted identifier became, or was dropped as.

STRING resolves every submitted identifier before it builds a network and the
network response says nothing about that step. Measured live on 2026-12-29
against the tools' own configs:

* ``STRING_get_network`` with ``identifiers='BRCA1\\rBRCA2\\rNOTAGENE123'`` and
  ``limit=0`` answered ``status: success`` with one BRCA1-BRCA2 edge. Three
  proteins in, two out, nothing marking the third.
* ``STRING_get_interaction_partners`` with ``'TP53\\rNOTAGENE123'`` answered
  2,396 partners of TP53, also a plain success.
* ``STRING_get_network`` with ``'MLL\\rTP53'`` answered one TP53-KMT2A edge and
  no part of the answer said the caller's MLL is that KMT2A.

These tests drive the registered class for each config's declared ``type``, so
they fail on the pre-fix tree where that type is the generic ``SpeciesRESTTool``
and ``metadata.query_coverage`` does not exist.
"""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from tooluniverse.tool_registry import get_tool_class_lazy

pytestmark = pytest.mark.unit

_CONFIG = Path(__file__).parents[2] / "src/tooluniverse/data/string_network_tools.json"

# What STRING answers for these symbols, measured 2026-12-29.
_STRING_IDS = {
    "BRCA1": "9606.ENSP00000418960",
    "BRCA2": "9606.ENSP00000369497",
    "TP53": "9606.ENSP00000269305",
    "KMT2A": "9606.ENSP00000436786",
}


def _tool(name):
    config = next(
        item for item in json.loads(_CONFIG.read_text()) if item["name"] == name
    )
    return get_tool_class_lazy(config["type"])(config)


def _response(payload):
    response = Mock(status_code=200, text="")
    response.json.return_value = payload
    return response


def _edge(a, b):
    return {
        "stringId_A": _STRING_IDS[a],
        "stringId_B": _STRING_IDS[b],
        "preferredName_A": a,
        "preferredName_B": b,
        "score": 0.999,
    }


def _mapping_record(index, submitted, preferred):
    return {
        "queryIndex": index,
        "queryItem": submitted,
        "stringId": _STRING_IDS[preferred],
        "preferredName": preferred,
    }


def _patch(monkeypatch, edges, mapping_rounds):
    """Serve one network response and a queue of get_string_ids responses."""
    posted = []

    def request(session, method, url, **kwargs):
        return _response(edges)

    def post(url, **kwargs):
        posted.append(kwargs.get("data", {}).get("identifiers"))
        payload = mapping_rounds.pop(0) if mapping_rounds else []
        return _response(payload)

    monkeypatch.setattr("tooluniverse.base_rest_tool.request_with_retry", request)
    monkeypatch.setattr("tooluniverse.string_tool.requests.post", post)
    return posted


def test_an_identifier_string_cannot_map_is_named_not_dropped(monkeypatch):
    posted = _patch(
        monkeypatch,
        [_edge("BRCA2", "BRCA1")],
        [[_mapping_record(0, "BRCA1", "BRCA1"), _mapping_record(1, "BRCA2", "BRCA2")]],
    )
    result = _tool("STRING_get_network").run(
        {"identifiers": "BRCA1\rBRCA2\rNOTAGENE123", "species": 9606, "limit": 0}
    )
    coverage = result["metadata"]["query_coverage"]
    assert coverage["unresolved_identifiers"] == ["NOTAGENE123"]
    assert "NOTAGENE123" in coverage["note"]
    assert coverage["submitted"] == ["BRCA1", "BRCA2", "NOTAGENE123"]
    # The mapping probe, then one re-probe of the omitted identifier: STRING
    # also omits a collapsed alias, and only the re-probe tells the two apart.
    assert posted == ["BRCA1\rBRCA2\rNOTAGENE123", "NOTAGENE123"]


def test_the_partner_tool_reports_the_same_silent_drop(monkeypatch):
    _patch(
        monkeypatch,
        [_edge("TP53", "BRCA1")],
        [[_mapping_record(0, "TP53", "TP53")]],
    )
    result = _tool("STRING_get_interaction_partners").run(
        {"identifiers": "TP53\rNOTAGENE123", "species": 9606, "limit": 3}
    )
    coverage = result["metadata"]["query_coverage"]
    assert coverage["unresolved_identifiers"] == ["NOTAGENE123"]
    # The row axis was already disclosed and must stay.
    assert result["metadata"]["total_results"] == 1


def test_a_renamed_identifier_is_named_as_renamed(monkeypatch):
    _patch(
        monkeypatch,
        [_edge("TP53", "KMT2A")],
        [[_mapping_record(0, "MLL", "KMT2A"), _mapping_record(1, "TP53", "TP53")]],
    )
    result = _tool("STRING_get_network").run(
        {"identifiers": "MLL\rTP53", "species": 9606, "limit": 0}
    )
    coverage = result["metadata"]["query_coverage"]
    mll = next(row for row in coverage["resolved"] if row["submitted"] == "MLL")
    assert mll["preferred_name"] == "KMT2A"
    assert mll["renamed"] is True
    assert coverage["unresolved_identifiers"] == []
    assert "MLL to KMT2A" in coverage["note"]


def test_an_alias_string_collapses_is_not_called_unknown(monkeypatch):
    """'MLL\\rKMT2A' answers queryIndex 1 only; MLL is an alias, not a miss."""
    posted = _patch(
        monkeypatch,
        [_edge("TP53", "KMT2A")],
        [
            [_mapping_record(1, "KMT2A", "KMT2A"), _mapping_record(2, "TP53", "TP53")],
            [_mapping_record(0, "MLL", "KMT2A")],
        ],
    )
    result = _tool("STRING_get_network").run(
        {"identifiers": "MLL\rKMT2A\rTP53", "species": 9606, "limit": 0}
    )
    coverage = result["metadata"]["query_coverage"]
    assert coverage["unresolved_identifiers"] == []
    assert [row["submitted"] for row in coverage["resolved"]] == [
        "MLL",
        "KMT2A",
        "TP53",
    ]
    assert posted == ["MLL\rKMT2A\rTP53", "MLL"]


def test_a_mapped_protein_with_no_edge_is_not_reported_as_unmapped(monkeypatch):
    _patch(
        monkeypatch,
        [],
        [[_mapping_record(0, "TP53", "TP53"), _mapping_record(1, "BRCA1", "BRCA1")]],
    )
    result = _tool("STRING_get_network").run(
        {"identifiers": "TP53\rBRCA1", "species": 9606, "limit": 0}
    )
    coverage = result["metadata"]["query_coverage"]
    assert coverage["unresolved_identifiers"] == []
    assert all(row["in_returned_network"] is False for row in coverage["resolved"])
    assert "no returned edge" in coverage["note"]


def test_the_common_case_costs_no_extra_request(monkeypatch):
    posted = _patch(monkeypatch, [_edge("TP53", "BRCA1")], [])
    result = _tool("STRING_get_network").run(
        {"identifiers": "TP53", "species": 9606, "limit": 5}
    )
    coverage = result["metadata"]["query_coverage"]
    assert posted == []
    assert coverage["mapping_checked"] is False
    assert coverage["unresolved_identifiers"] == []


def test_a_failed_mapping_probe_claims_nothing(monkeypatch):
    def request(session, method, url, **kwargs):
        return _response([_edge("BRCA2", "BRCA1")])

    def post(url, **kwargs):
        return Mock(status_code=503, text="")

    monkeypatch.setattr("tooluniverse.base_rest_tool.request_with_retry", request)
    monkeypatch.setattr("tooluniverse.string_tool.requests.post", post)
    result = _tool("STRING_get_network").run(
        {"identifiers": "BRCA1\rBRCA2\rNOTAGENE123", "species": 9606, "limit": 0}
    )
    coverage = result["metadata"]["query_coverage"]
    assert coverage["mapping_checked"] is False
    assert "unresolved_identifiers" not in coverage
    assert "could not be reached" in coverage["note"]
