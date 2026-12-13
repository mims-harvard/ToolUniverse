"""EnsemblPheno_get_by_gene must surface the disease accession it declares.

The gene handler read `attributes["external_reference"]`, but Ensembl's
phenotype/gene endpoint names that attribute `external_id` -- the OMIM MIM
number, Orphanet ID or GenCC/HGNC id for the disease. So `external_references`,
a field the tool declares and returns, was null on every row although roughly a
third of them carry a source-specific disease id. The sibling term handler
already falls back to `external_id`; the gene handler did not.

Measured live against
https://rest.ensembl.org/phenotype/gene/homo_sapiens/BRCA2?content-type=application/json
-- the attribute key present on entries is `external_id` (e.g. Orphanet "178",
MIM morbid "605724", GenCC "HGNC:1101"), never `external_reference`.

All assertions run against a synthetic Ensembl payload -- no network.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

import tooluniverse
from tooluniverse.ensembl_phenotype_tool import EnsemblPhenotypeTool

pytestmark = pytest.mark.unit

CONFIG = next(
    c
    for c in json.loads(
        (
            Path(tooluniverse.__file__).parent / "data" / "ensembl_phenotype_tools.json"
        ).read_text()
    )
    if c["name"] == "EnsemblPheno_get_by_gene"
)

# Mirrors the real BRCA2 payload: Orphanet/MIM/GenCC entries carry the disease
# accession under `external_id`; Cancer Gene Census rows carry no attributes.
PAYLOAD = [
    {
        "description": "Chordoma",
        "source": "Orphanet",
        "location": "13:32315086-32400268",
        "Gene": "ENSG00000139618",
        "ontology_accessions": ["Orphanet:178"],
        "attributes": {"external_id": "178"},
    },
    {
        "description": "FANCONI ANEMIA, COMPLEMENTATION GROUP D1",
        "source": "MIM morbid",
        "location": "13:32315086-32400268",
        "Gene": "ENSG00000139618",
        "ontology_accessions": [],
        "attributes": {"external_id": "605724"},
    },
    {
        "description": "breast-ovarian cancer, familial",
        "source": "Cancer Gene Census",
        "location": "13:32315086-32400268",
        "Gene": "ENSG00000139618",
        "ontology_accessions": [],
    },
]


def _run(payload):
    tool = EnsemblPhenotypeTool(
        {
            "name": "EnsemblPheno_get_by_gene",
            "fields": {"endpoint_type": "gene"},
        }
    )

    class _Response:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    with patch(
        "tooluniverse.ensembl_phenotype_tool.requests.get",
        return_value=_Response(),
    ):
        result = tool.run({"gene": "BRCA2"})
    assert result["status"] == "success"
    return result["data"]["phenotypes"]


def test_external_id_is_surfaced_as_external_references():
    phenos = {p["description"]: p for p in _run(PAYLOAD)}
    # Old behaviour read external_reference (absent) -> None on every row.
    assert phenos["Chordoma"]["external_references"] == "178"
    assert (
        phenos["FANCONI ANEMIA, COMPLEMENTATION GROUP D1"]["external_references"]
        == "605724"
    )


def test_entries_without_an_accession_stay_null():
    phenos = {p["description"]: p for p in _run(PAYLOAD)}
    assert phenos["breast-ovarian cancer, familial"]["external_references"] is None


def test_other_fields_unchanged():
    chordoma = next(p for p in _run(PAYLOAD) if p["description"] == "Chordoma")
    assert chordoma["source"] == "Orphanet"
    assert chordoma["gene_ensembl_id"] == "ENSG00000139618"
    assert chordoma["ontology_accessions"] == ["Orphanet:178"]
