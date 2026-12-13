"""Guard: GTDB_get_genome must surface the GTDB taxonomy the card answers.

Measured live against https://gtdb-api.ecogenomic.org/genome/<acc>/card: the
card answers the GTDB classification under the camelCase key
``metadataTaxonomy`` (per-rank ``gtdbDomain``..``gtdbSpecies`` plus
``ncbi_taxonomy`` and the representative-genome flags). The wrapper read
``metadata_taxonomy`` -- a key the card never sends -- so ``gtdb_taxonomy`` was
an empty ``{}`` on every genome lookup, even though the return_schema promised
"domain to species rank assignments". The database exists to give a
genome-based taxonomy; dropping it is the substance of the tool.

The same card also answers the type-material status, the species cluster the
genome belongs to and that cluster's size; those were dropped as well.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.gtdb_tool import GTDBTool

pytestmark = pytest.mark.unit


# A faithful slice of a real card response (GCF_009731575.1, Akkermansia
# muciniphila), keeping the exact upstream key spellings.
CARD = {
    "genome": {"accession": "GCF_009731575.1", "name": "Akkermansia muciniphila"},
    "metadata_nucleotide": {"gc_percentage": 55.8},
    "metadata_gene": {"checkm_completeness": 99.5},
    "metadata_ncbi": {"ncbi_genbank_assembly_accession": "GCA_009731575.1"},
    "metadataTaxonomy": {
        "gtdbDomain": "d__Bacteria",
        "gtdbPhylum": "p__Verrucomicrobiota",
        "gtdbClass": "c__Verrucomicrobiia",
        "gtdbOrder": "o__Verrucomicrobiales",
        "gtdbFamily": "f__Akkermansiaceae",
        "gtdbGenus": "g__Akkermansia",
        "gtdbSpecies": "s__Akkermansia muciniphila",
        "ncbi_taxonomy": "d__Bacteria;p__Verrucomicrobiota;s__Akkermansia muciniphila",
        "gtdb_representative": False,
    },
    "ncbiTaxonomyFiltered": [
        {"taxon": "d__Bacteria", "taxonId": "2"},
        {"taxon": "s__Akkermansia muciniphila", "taxonId": "239935"},
    ],
    "gtdbTypeDesignation": "not type material",
    "metadata_type_material": {"gtdbTypeDesignation": "not type material"},
    "speciesRepName": "GCA_000020225.1",
    "speciesClusterCount": 1372,
    "markerSummary": {"bac_n_unique": 114},
    "subunit_summary": "5S/16S/23S",
    "lpsnUrl": "https://lpsn.dsmz.de/species/akkermansia-muciniphila",
}


def _tool():
    return GTDBTool({"name": "GTDB_get_genome", "fields": {"operation": "get_genome"}})


def _run(monkeypatch):
    tool = _tool()

    def fake_make_request(path, params=None):
        if path.endswith("/card"):
            return {"ok": True, "data": CARD}
        return {"ok": True, "data": []}  # taxon-history

    monkeypatch.setattr(tool, "_make_request", fake_make_request)
    return tool._get_genome({"accession": "GCF_009731575.1"})


def test_gtdb_taxonomy_is_not_empty(monkeypatch):
    data = _run(monkeypatch)["data"]
    tax = data["gtdb_taxonomy"]
    # RED on origin/main: it read metadata_taxonomy and returned {}.
    assert tax, "gtdb_taxonomy is empty; the card answers it under metadataTaxonomy"
    assert tax.get("gtdbSpecies") == "s__Akkermansia muciniphila"
    assert tax.get("gtdbDomain") == "d__Bacteria"


def test_type_material_and_species_cluster_surface(monkeypatch):
    data = _run(monkeypatch)["data"]
    assert data["type_designation"] == "not type material"
    assert data["species_representative"] == "GCA_000020225.1"
    assert data["species_cluster_count"] == 1372
    assert data["ncbi_taxonomy"] and data["ncbi_taxonomy"][0]["taxon"] == "d__Bacteria"
    assert data["subunit_summary"] == "5S/16S/23S"


def test_reads_the_camelcase_key():
    source = (
        Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "gtdb_tool.py"
    ).read_text()
    assert 'data.get("metadataTaxonomy"' in source
    assert 'data.get("metadata_taxonomy"' not in source, (
        "metadata_taxonomy is not a key the GTDB card sends"
    )
