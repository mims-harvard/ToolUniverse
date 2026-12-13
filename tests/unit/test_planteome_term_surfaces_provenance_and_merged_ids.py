"""Planteome term lookups must surface the definition citation and merged ids.

`Planteome_get_term` is a detail tool whose description promises "the full
definition" of an ontology term, and `Planteome_search_terms` returns the same
term shape. Both projected id, label, definition, source, obsolete flag and
synonyms but dropped the term's own provenance and identity: `definition_xref`
(the citation behind the definition), `alternate_id` (the secondary/merged
accessions the term absorbed), `idspace` (the ontology the accession belongs to)
and `subset` (slim membership). A definition with no citation cannot be checked,
and a lookup of a merged accession cannot be resolved without `alternate_id`.

Measured live: GO:0009555 carries alternate_id ['GO:0009564','GO:0048231'] and
definition_xref ['GOC:mtg_plant','GOC:tb','GOC:mtg_sensu']; PO:0025281 carries
definition_xref ['POC:curators'] and subset ['Gymnosperms','Angiosperm']. None
reached the caller before this change (annotation search was already complete;
only the term shape was thin).
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from jsonschema import validate

from tooluniverse.planteome_tool import PlanteomeTool, _TERM_FIELDS

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parents[2] / "src" / "tooluniverse" / "data" / "planteome_tools.json"
)

# field -> why it is the substance of an ontology term, not a Solr ancestor expansion.
MEASURED_TERM_FIELDS = {
    "definition_xref": "the citation behind the definition; without it the definition cannot be checked",
    "alternate_id": "merged/secondary accessions; a lookup of an old id resolves through it",
    "idspace": "the ontology the accession belongs to (GO/PO/TO)",
    "subset": "slim/subset membership",
}

# A Planteome /entity/terms document for GO:0009555 (trimmed to the real keys).
TERM_DOC = {
    "id": "GO:0009555",
    "annotation_class": "GO:0009555",
    "annotation_class_label": "pollen development",
    "description": "The process whose specific outcome is the progression of the pollen grain.",
    "definition_xref": ["GOC:mtg_plant", "GOC:tb", "GOC:mtg_sensu"],
    "alternate_id": ["GO:0009564", "GO:0048231"],
    "idspace": "GO",
    "subset": ["goslim_plant"],
    "source": "biological_process",
    "is_obsolete": False,
    "synonym": ["microgametogenesis"],
    # ancestor expansions that must stay out:
    "isa_closure": ["GO:0009555", "GO:0048437"],
    "taxon_closure": ["NCBITaxon:1"],
    "topology_graph_json": "{}",
}


def _config(name):
    return next(c for c in json.loads(CONFIG_PATH.read_text()) if c["name"] == name)


def _response(payload):
    resp = MagicMock(status_code=200)
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def test_term_fields_include_each_measured_field():
    """_TERM_FIELDS carries each measured provenance/identity field."""
    for field, reason in MEASURED_TERM_FIELDS.items():
        assert field in _TERM_FIELDS, f"{field} missing from _TERM_FIELDS ({reason})"


def test_get_term_surfaces_definition_xref_and_alternate_id():
    """get_term returns the definition citation, merged ids, idspace and subset."""
    payload = {"status": "success", "data": [TERM_DOC]}
    with patch("tooluniverse.planteome_tool.requests.get", return_value=_response(payload)):
        result = PlanteomeTool(_config("Planteome_get_term")).run({"term_id": "GO:0009555"})
    data = result["data"]
    for field, reason in MEASURED_TERM_FIELDS.items():
        assert field in data, f"{field} missing ({reason})"
    assert data["definition_xref"] == ["GOC:mtg_plant", "GOC:tb", "GOC:mtg_sensu"]
    assert data["alternate_id"] == ["GO:0009564", "GO:0048231"]
    assert data["idspace"] == "GO"
    assert data["subset"] == ["goslim_plant"]
    # ancestor expansions stay out
    assert "isa_closure" not in data and "taxon_closure" not in data
    validate(data, _config("Planteome_get_term")["return_schema"])


def test_search_terms_surfaces_the_same_fields():
    """Search hits carry the same provenance/identity fields and validate."""
    payload = {"data": [TERM_DOC]}
    with patch("tooluniverse.planteome_tool.requests.get", return_value=_response(payload)):
        result = PlanteomeTool(_config("Planteome_search_terms")).run(
            {"query": "pollen development", "limit": 3}
        )
    hit = result["data"][0]
    for field in MEASURED_TERM_FIELDS:
        assert field in hit
    assert hit["definition_xref"] == ["GOC:mtg_plant", "GOC:tb", "GOC:mtg_sensu"]
    validate(result["data"], _config("Planteome_search_terms")["return_schema"])
