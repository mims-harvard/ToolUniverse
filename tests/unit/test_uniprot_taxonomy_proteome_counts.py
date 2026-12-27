"""UniProt taxonomy must surface the proteome counts beside the protein ones.

A UniProt taxonomy `statistics` object carries four counts:
``reviewedProteinCount``, ``unreviewedProteinCount``, ``proteomeCount`` and
``referenceProteomeCount``. Both handlers built a statistics dict from only the
two protein counts, so whether UniProt holds a (reference) proteome for the
taxon -- a different and often more useful fact than its protein total, for a
tool whose own description is about cross-referencing species in protein
databases -- had no path to the caller.

Measured live before the fix: taxon 9606's statistics returned
reviewed/unreviewed only, while the raw record also held
``proteomeCount: 2`` and ``referenceProteomeCount: 1``.

Mocks the HTTP layer against the real record shape. Red on origin/main: the
proteome counts are absent from both outputs and undeclared in both schemas.
"""

import json
from pathlib import Path

import tooluniverse.uniprot_taxonomy_tool as tax_mod
from tooluniverse.uniprot_taxonomy_tool import UniProtTaxonomyTool

_STATS = {
    "reviewedProteinCount": 20430,
    "unreviewedProteinCount": 306724,
    "proteomeCount": 2,
    "referenceProteomeCount": 1,
}

_TAXON = {
    "taxonId": 9606,
    "scientificName": "Homo sapiens",
    "commonName": "Human",
    "mnemonic": "HUMAN",
    "rank": "species",
    "lineage": [],
    "statistics": _STATS,
}

_SEARCH = {"results": [dict(_TAXON)]}


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload
        self.url = "https://rest.uniprot.org/taxonomy/9606"

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_get_taxon_statistics_carry_proteome_counts(monkeypatch):
    monkeypatch.setattr(tax_mod.requests, "get", lambda *a, **k: _FakeResp(_TAXON))
    tool = UniProtTaxonomyTool({"fields": {"endpoint": "get_taxon"}})
    out = tool.run({"taxon_id": "9606"})
    stats = out["data"]["statistics"]
    assert stats["proteome_count"] == 2
    assert stats["reference_proteome_count"] == 1


def test_search_row_carries_proteome_counts(monkeypatch):
    monkeypatch.setattr(tax_mod.requests, "get", lambda *a, **k: _FakeResp(_SEARCH))
    tool = UniProtTaxonomyTool({"fields": {"endpoint": "search"}})
    out = tool.run({"query": "human", "size": 1})
    row = out["data"][0]
    assert row["proteome_count"] == 2
    assert row["reference_proteome_count"] == 1


def test_both_schemas_declare_proteome_counts():
    cfg = json.loads(
        (
            Path(tax_mod.__file__).parent / "data" / "uniprot_taxonomy_tools.json"
        ).read_text()
    )
    get_taxon = [t for t in cfg if t["name"] == "UniProtTaxonomy_get_taxon"][0]
    stats_props = get_taxon["return_schema"]["oneOf"][0]["properties"]["statistics"][
        "properties"
    ]
    assert "proteome_count" in stats_props
    assert "reference_proteome_count" in stats_props

    search = [t for t in cfg if t["name"] == "UniProtTaxonomy_search"][0]
    row_props = search["return_schema"]["oneOf"][0]["items"]["properties"]
    assert "proteome_count" in row_props
    assert "reference_proteome_count" in row_props
