import json
from pathlib import Path

import pytest
from jsonschema import validate

from tooluniverse.thalemine_tool import ThaleMineTool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[2]
CONFIGS = {
    config["name"]: config
    for config in json.loads(
        (ROOT / "src/tooluniverse/data/thalemine_tools.json").read_text()
    )
}


class _Response:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_get_gene_maps_columns_and_validates(monkeypatch):
    # InterMine returns rows positionally in the requested view order.
    payload = {
        "wasSuccessful": True,
        "results": [
            [
                "AT4G18960",
                "AG",
                "AGAMOUS",
                "K-box region and MADS-box transcription factor family protein",
                "K-box region and MADS-box transcription factor family protein ",
                "Floral homeotic gene encoding a MADS domain transcription factor.",
                "K-box ...;(source:Araport11)",
                "AG",
                "Chr4",
                10382856,
                10388539,
                "1",
                "Arabidopsis thaliana",
            ]
        ],
    }
    captured = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        captured["params"] = params
        captured["headers"] = headers
        return _Response(payload)

    monkeypatch.setattr("tooluniverse.thalemine_tool.requests.get", fake_get)
    config = CONFIGS["ThaleMine_get_gene"]
    out = ThaleMineTool(config).run({"gene": "AG"})

    assert out["status"] == "success"
    gene = out["data"][0]
    assert gene["locus"] == "AT4G18960"
    assert gene["symbol"] == "AG"
    assert gene["name"] == "AGAMOUS"
    assert gene["tair_curator_summary"].startswith("Floral homeotic gene")
    assert gene["start"] == 10382856
    # LOOKUP constraint + organism scoping and a UA header are actually sent.
    assert 'op="LOOKUP"' in captured["params"]["query"]
    assert "A. thaliana" in captured["params"]["query"]
    assert "ToolUniverse" in captured["headers"]["User-Agent"]
    validate(out, config["return_schema"])


def test_get_gene_empty_is_error(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.thalemine_tool.requests.get",
        lambda *a, **k: _Response({"wasSuccessful": True, "results": []}),
    )
    config = CONFIGS["ThaleMine_get_gene"]
    out = ThaleMineTool(config).run({"gene": "ATNOTAGENE999"})
    assert out["status"] == "error"
    assert "error" in out
    validate(out, config["return_schema"])


def test_missing_gene_argument_is_error():
    config = CONFIGS["ThaleMine_get_gene"]
    out = ThaleMineTool(config).run({})
    assert out["status"] == "error"
    validate(out, config["return_schema"])


def test_get_publications_maps_and_respects_limit(monkeypatch):
    payload = {
        "wasSuccessful": True,
        "results": [
            [
                "32890394",
                "Genome-wide binding of SEP3 and AG.",
                2020,
                "Lai X",
                "Nucleic Acids Res",
            ],
            [
                "29218596",
                "Regulation of floral meristem activity.",
                2018,
                "Uemura A",
                "Plant Reprod",
            ],
        ],
    }
    captured = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        captured["params"] = params
        return _Response(payload)

    monkeypatch.setattr("tooluniverse.thalemine_tool.requests.get", fake_get)
    config = CONFIGS["ThaleMine_get_gene_publications"]
    out = ThaleMineTool(config).run({"gene": "AT4G18960", "limit": 2})

    assert out["status"] == "success"
    assert out["metadata"]["publication_count"] == 2
    assert out["data"][0]["pubmed_id"] == "32890394"
    assert out["data"][0]["first_author"] == "Lai X"
    # limit is forwarded as the InterMine page size, newest-first sort applied.
    assert captured["params"]["size"] == "2"
    assert "year desc" in captured["params"]["query"]
    validate(out, config["return_schema"])


def test_publications_limit_out_of_range_is_error():
    """A limit outside 1-200 is rejected as an error envelope."""
    config = CONFIGS["ThaleMine_get_gene_publications"]
    out = ThaleMineTool(config).run({"gene": "AG", "limit": 500})
    assert out["status"] == "error"
    validate(out, config["return_schema"])


def test_unsuccessful_upstream_is_surfaced(monkeypatch):
    """An InterMine wasSuccessful=false payload becomes an error envelope."""
    monkeypatch.setattr(
        "tooluniverse.thalemine_tool.requests.get",
        lambda *a, **k: _Response({"wasSuccessful": False, "error": "bad path"}),
    )
    config = CONFIGS["ThaleMine_get_gene"]
    out = ThaleMineTool(config).run({"gene": "AG"})
    assert out["status"] == "error"
    assert out["error"] == "bad path"
