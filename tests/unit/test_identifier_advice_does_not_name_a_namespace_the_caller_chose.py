"""A generic identifier parameter has no fixed kind of its own.

Bioregistry_resolve_reference, BridgeDb_xrefs and
resolve_identifier_for_gene_or_protein all take a namespace-selecting parameter
beside the identifier, and document the identifier with one example per
namespace ("'P04637' for UniProt, '17234' for ChEBI, '0006915' for GO"). The
advice layer matched the first example's vocabulary and announced the kind the
parameter "needs", so a ChEBI lookup that found nothing was answered "'notanid'
is not a UniProt accession, which identifier needs", and a lookup the caller
had scoped with namespace='uniprot' was told its identifier is not an Ensembl
gene ID.
"""

import json
from pathlib import Path

import pytest

from tooluniverse import identifier_advice
from tooluniverse.identifier_advice import with_identifier_advice


_DATA = Path(__file__).resolve().parents[2] / "src/tooluniverse/data"


def _config(filename, name):
    configs = json.loads((_DATA / filename).read_text())
    return next(config for config in configs if config["name"] == name)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """The advice layer must not reach MyGene from a unit test."""
    monkeypatch.setattr(
        identifier_advice, "_look_up", lambda name: pytest.fail("looked a gene up")
    )


@pytest.mark.parametrize(
    "filename,name,arguments",
    [
        (
            "bioregistry_tools.json",
            "Bioregistry_resolve_reference",
            {"prefix": "chebi", "identifier": "notanid"},
        ),
        (
            "bridgedb_tools.json",
            "BridgeDb_xrefs",
            {"source": "HMDB", "identifier": "NOTREAL"},
        ),
        (
            "compound_identifier_tools.json",
            "resolve_identifier_for_gene_or_protein",
            {"namespace": "uniprot", "identifier": "NOTREAL"},
        ),
    ],
)
def test_a_namespace_chosen_by_the_caller_is_not_overridden_by_advice(
    filename, name, arguments
):
    config = _config(filename, name)
    failed = {"status": "error", "error": "nothing resolved"}
    advised = with_identifier_advice(config, arguments, failed)

    assert advised["error"] == "nothing resolved", advised
    assert "metadata" not in advised or "note" not in advised.get("metadata", {})


def test_a_parameter_that_really_does_fix_one_kind_still_gets_advice(monkeypatch):
    monkeypatch.setattr(identifier_advice, "_look_up", lambda name: [])
    config = {
        "name": "Example_get_domains",
        "parameter": {
            "properties": {
                "accession": {"description": "UniProt accession, e.g. 'P04637'."}
            }
        },
    }
    advised = with_identifier_advice(
        config, {"accession": "EGFR"}, {"status": "error", "error": "HTTP 404"}
    )

    assert "is not a UniProt accession" in advised["error"]
