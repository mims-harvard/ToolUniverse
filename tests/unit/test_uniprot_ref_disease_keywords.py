"""UniProtRef_get_disease must surface the disease's controlled keywords.

A UniProt disease record carries `keywords` -- the controlled annotation terms
(e.g. KW-0523 "Neurodegeneration") that tie the disease to UniProt's keyword
vocabulary. The sibling search handler (`_search_diseases`) returns them, and
the disease detail record carries them, but `_get_disease` -- the tool a caller
reaches for the full entry -- dropped them, so those terms had no path to the
caller.

Measured live before the fix against DI-00001: the detail output's keys were
id/name/acronym/definition/alternative_names/cross_references and the two
protein counts, with no `keywords`, while the raw record held
[{"name": "Neurodegeneration", "id": "KW-0523"}].

Mocks the HTTP layer so it asserts the handler against the real record shape
without a network call. Red on origin/main: `keywords` is absent from the
output and undeclared in the schema.
"""

import json
from pathlib import Path

import tooluniverse.uniprot_ref_tool as ref_mod
from tooluniverse.uniprot_ref_tool import UniProtRefTool

_DISEASE_RECORD = {
    "id": "DI-00001",
    "name": "17-beta-hydroxysteroid dehydrogenase 3 deficiency",
    "acronym": "HSD17B3D",
    "definition": "An autosomal recessive disorder ...",
    "alternativeNames": ["Pseudohermaphroditism, male"],
    "crossReferences": [
        {"databaseType": "MIM", "id": "264300", "properties": ["phenotype"]}
    ],
    "statistics": {"reviewedProteinCount": 1, "unreviewedProteinCount": 0},
    "keywords": [{"name": "Neurodegeneration", "id": "KW-0523"}],
}


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_get_disease_returns_keywords(monkeypatch):
    monkeypatch.setattr(
        ref_mod.requests, "get", lambda *a, **k: _FakeResp(_DISEASE_RECORD)
    )
    tool = UniProtRefTool({"fields": {"endpoint": "get_disease"}})
    out = tool.run({"disease_id": "DI-00001"})
    assert out["status"] == "success"
    assert "keywords" in out["data"], (
        "the disease's controlled keywords must be returned, as the sibling "
        "search already does"
    )
    assert out["data"]["keywords"] == [{"name": "Neurodegeneration", "id": "KW-0523"}]


def test_get_disease_keywords_empty_when_absent(monkeypatch):
    record = dict(_DISEASE_RECORD)
    record.pop("keywords")
    monkeypatch.setattr(ref_mod.requests, "get", lambda *a, **k: _FakeResp(record))
    tool = UniProtRefTool({"fields": {"endpoint": "get_disease"}})
    out = tool.run({"disease_id": "DI-00001"})
    assert out["data"]["keywords"] == []


def test_get_disease_schema_declares_keywords():
    cfg = json.loads(
        (
            Path(ref_mod.__file__).parent / "data" / "uniprot_ref_tools.json"
        ).read_text()
    )
    tool = [t for t in cfg if t["name"] == "UniProtRef_get_disease"][0]
    props = tool["return_schema"]["oneOf"][0]["properties"]
    assert "keywords" in props, "get_disease schema must declare keywords"
