"""GBIF_parse_name must keep the basionym year, the hybrid marker and the
marker-bearing canonical name.

The parser's own description promises "bracket (basionym) authorship and year"
and "the canonical name", yet the wrapper's field projection carried
``bracketAuthorship`` without its paired ``bracketYear`` and only the plain
``canonicalName`` (which strips the rank marker and the hybrid sign). Measured
live against https://api.gbif.org/v1/parser/name :

- "Panthera leo (Linnaeus, 1758)" -> ``bracketYear`` "1758", ``year`` null.
  The original description year was dropped from every recombined name while
  the describer (``bracketAuthorship`` "Linnaeus") was kept.
- "Quercus robur subsp. robur L." -> ``canonicalName`` "Quercus robur robur"
  (marker collapsed), ``canonicalNameWithMarker`` "Quercus robur subsp. robur".
- "xAgropogon littoralis" -> ``notho`` "GENERIC"; only this field and
  ``canonicalNameWithMarker`` ("xAgropogon littoralis") record that the name
  is a hybrid once the plain canonical name has stripped the "x".

These fixtures mirror the real upstream records. The test fails on the
pre-fix wrapper (the three keys absent from every row) and on the pre-fix
return_schema (the three keys undeclared).
"""

import json
from pathlib import Path

import pytest

from tooluniverse.gbif_taxonomy_tool import GBIFTaxonomyTool

pytestmark = pytest.mark.unit

# Records as returned by GBIF's POST /parser/name (abridged to the parsed
# component keys; values are the live responses).
_RAW = [
    {
        "scientificName": "Panthera leo (Linnaeus, 1758)",
        "type": "SCIENTIFIC",
        "genusOrAbove": "Panthera",
        "specificEpithet": "leo",
        "bracketAuthorship": "Linnaeus",
        "bracketYear": "1758",
        "parsed": True,
        "parsedPartially": False,
        "canonicalName": "Panthera leo",
        "canonicalNameWithMarker": "Panthera leo",
        "canonicalNameComplete": "Panthera leo (Linnaeus, 1758)",
        "rankMarker": "sp.",
    },
    {
        "scientificName": "Quercus robur subsp. robur L.",
        "type": "SCIENTIFIC",
        "genusOrAbove": "Quercus",
        "specificEpithet": "robur",
        "infraSpecificEpithet": "robur",
        "authorship": "L.",
        "parsed": True,
        "parsedPartially": False,
        "canonicalName": "Quercus robur robur",
        "canonicalNameWithMarker": "Quercus robur subsp. robur",
        "canonicalNameComplete": "Quercus robur subsp. robur",
        "rankMarker": "subsp.",
    },
    {
        "scientificName": "xAgropogon littoralis",
        "type": "SCIENTIFIC",
        "genusOrAbove": "Agropogon",
        "specificEpithet": "littoralis",
        "notho": "GENERIC",
        "parsed": True,
        "parsedPartially": False,
        "canonicalName": "Agropogon littoralis",
        "canonicalNameWithMarker": "×Agropogon littoralis",
        "canonicalNameComplete": "×Agropogon littoralis",
        "rankMarker": "sp.",
    },
]


def _run(monkeypatch):
    def fake_post(url, body, timeout):
        return True, _RAW, None

    monkeypatch.setattr(
        "tooluniverse.gbif_taxonomy_tool._http_post_json", fake_post
    )
    tool = GBIFTaxonomyTool(
        {"fields": {"operation": "parse_name", "base_url": "https://example.test"}}
    )
    result = tool.run({"names": [r["scientificName"] for r in _RAW]})
    assert result["status"] == "success"
    return result["data"]


def test_recombined_name_keeps_its_basionym_year(monkeypatch):
    rows = _run(monkeypatch)
    panthera = rows[0]
    assert "bracketYear" in panthera, "bracketYear must reach the caller"
    # The year of original description, which `year` does not carry here.
    assert panthera["bracketYear"] == "1758"
    assert panthera["year"] is None
    # The describer was already kept; the year must travel with it.
    assert panthera["bracketAuthorship"] == "Linnaeus"


def test_infraspecific_name_keeps_the_marker_bearing_canonical(monkeypatch):
    rows = _run(monkeypatch)
    quercus = rows[1]
    assert "canonicalNameWithMarker" in quercus
    # The plain canonical collapses the rank marker; only this field keeps it.
    assert quercus["canonicalNameWithMarker"] == "Quercus robur subsp. robur"
    assert quercus["canonicalName"] == "Quercus robur robur"


def test_hybrid_name_keeps_its_notho_rank(monkeypatch):
    rows = _run(monkeypatch)
    hybrid = rows[2]
    assert "notho" in hybrid, "notho must reach the caller"
    assert hybrid["notho"] == "GENERIC"
    # Non-hybrids carry null, not a missing key.
    assert rows[0]["notho"] is None


def test_return_schema_declares_the_restored_fields():
    cfg_path = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "tooluniverse"
        / "data"
        / "gbif_taxonomy_tools.json"
    )
    cfg = json.loads(cfg_path.read_text())
    parse = [t for t in cfg if t["name"] == "GBIF_parse_name"][0]
    branch = [
        b
        for b in parse["return_schema"]["oneOf"]
        if "error" not in (b.get("properties") or {})
    ][0]
    props = branch["items"]["properties"]
    for name in ("bracketYear", "canonicalNameWithMarker", "notho"):
        assert name in props, f"{name} returned but not declared in return_schema"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
