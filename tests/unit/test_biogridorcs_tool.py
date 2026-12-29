"""Mocked unit tests for the BioGRID-ORCS CRISPR-screen tool.

No live BioGRID access key is available in this environment, so these tests
monkeypatch ``requests.get`` with a canned ORCS JSON payload and assert that
(a) the tool gates off cleanly with a clear message when the key is unset,
(b) the access key is sent as the ``accesskey`` query parameter, and
(c) the ORCS JSON is parsed into the standard success envelope.
"""

import pytest

from tooluniverse.biogridorcs_tool import BioGRIDORCSTool

pytestmark = pytest.mark.unit


_CONFIG = {
    "name": "BioGRIDORCS_get_gene_screens",
    "type": "BioGRIDORCSTool",
    "fields": {"operation": "get_gene_screens"},
    "parameter": {"type": "object", "properties": {}, "required": ["gene_id"]},
}

# Shape mirrors the real ORCS webservice: a JSON object keyed by record id.
_CANNED = {
    "SCREEN:12345": {
        "SCREEN_ID": "1",
        "OFFICIAL_SYMBOL": "TP53",
        "IDENTIFIER_ID": "7157",
        "ORGANISM_ID": "9606",
        "SCORE.1": "-2.31",
        "HIT": "YES",
    }
}


class _FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = "canned"

    def json(self):
        return self._payload


def _tool():
    return BioGRIDORCSTool(dict(_CONFIG))


def test_missing_key_returns_clear_error(monkeypatch):
    """Unset key gates off with a message naming the env var and register URL."""
    monkeypatch.delenv("BIOGRID_ACCESS_KEY", raising=False)
    result = _tool().run({"gene_id": 7157, "operation": "get_gene_screens"})
    assert result["status"] == "error"
    assert "BIOGRID_ACCESS_KEY" in result["error"]
    assert "webservice.thebiogrid.org" in result["error"]


def test_get_gene_screens_sends_accesskey_and_parses(monkeypatch):
    """accesskey/format are sent as query params and ORCS JSON parses into the envelope."""
    monkeypatch.setenv("BIOGRID_ACCESS_KEY", "0123456789abcdef0123456789abcdef")
    captured = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        captured["url"] = url
        captured["params"] = params
        captured["headers"] = headers
        captured["timeout"] = timeout
        return _FakeResponse(200, _CANNED)

    monkeypatch.setattr("tooluniverse.biogridorcs_tool.requests.get", fake_get)

    result = _tool().run({"gene_id": 7157, "operation": "get_gene_screens"})

    # accesskey carried as a query param, not hardcoded, with JSON + gene path.
    assert captured["params"]["accesskey"] == "0123456789abcdef0123456789abcdef"
    assert captured["params"]["format"] == "json"
    assert captured["params"]["hit"] == "yes"
    assert captured["url"].endswith("/gene/7157/")
    assert captured["timeout"] == 30
    assert "User-Agent" in captured["headers"]

    # Parsed into the standard envelope.
    assert result["status"] == "success"
    assert result["data"] == _CANNED
    assert result["metadata"]["source"] == "BioGRID-ORCS"
    assert result["metadata"]["record_count"] == 1
    assert result["metadata"]["gene_id"] == "7157"


def test_list_screens_maps_organism_name_to_taxid(monkeypatch):
    """An organism name is mapped to its NCBI taxid for the organismID filter."""
    monkeypatch.setenv("BIOGRID_ACCESS_KEY", "0123456789abcdef0123456789abcdef")
    captured = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        captured["url"] = url
        captured["params"] = params
        return _FakeResponse(200, {})

    monkeypatch.setattr("tooluniverse.biogridorcs_tool.requests.get", fake_get)

    cfg = dict(
        _CONFIG, name="BioGRIDORCS_list_screens", fields={"operation": "list_screens"}
    )
    result = BioGRIDORCSTool(cfg).run(
        {"organism": "Homo sapiens", "operation": "list_screens"}
    )

    assert captured["url"].endswith("/screens/")
    # The shared species table writes taxon ids as text; requests urlencodes
    # 9606 and "9606" identically.
    assert str(captured["params"]["organismID"]) == "9606"
    assert result["status"] == "success"


def test_http_error_surfaces_orcs_message(monkeypatch):
    """A non-200 ORCS response surfaces its MESSAGE in the error envelope."""
    monkeypatch.setenv("BIOGRID_ACCESS_KEY", "0123456789abcdef0123456789abcdef")

    def fake_get(url, params=None, headers=None, timeout=None):
        return _FakeResponse(
            401, {"STATUS": "ERROR", "MESSAGE": ["Your Access Key is Not Valid"]}
        )

    monkeypatch.setattr("tooluniverse.biogridorcs_tool.requests.get", fake_get)

    result = _tool().run({"gene_id": 7157, "operation": "get_gene_screens"})
    assert result["status"] == "error"
    assert "Your Access Key is Not Valid" in result["error"]


def test_missing_gene_id_returns_error(monkeypatch):
    """A missing required gene_id returns an error, not an exception."""
    monkeypatch.setenv("BIOGRID_ACCESS_KEY", "0123456789abcdef0123456789abcdef")
    result = _tool().run({"operation": "get_gene_screens"})
    assert result["status"] == "error"
    assert "gene_id" in result["error"]
