"""Ensembl info tools dropped fields their own descriptions are about.

Ensembl_get_assembly_info is a detail tool whose description is explicitly
about "interpreting genomic coordinates", yet it dropped
``default_coord_system_version`` -- the coordinate-system version a position is
actually expressed in ("GRCh38"), which is a different string from the
patch-level ``assembly_name`` it did return ("GRCh38.p14"). It also dropped the
rest of the genebuild provenance (``genebuild_initial_release_date``,
``genebuild_start_date``) while returning ``genebuild_method`` and
``genebuild_last_update``.

Ensembl_get_species_info is a name-resolution catalog (it filters by name and
common name) and dropped ``aliases`` -- the other names Ensembl accepts for a
species (human's include 'hsapiens', 'hsap', '9606'), populated for 68 of the
356 species and absent from every row.

Payloads captured live from /info/assembly/homo_sapiens and /info/species.
"""

from unittest.mock import patch

import pytest

from tooluniverse.ensembl_info_tool import EnsemblInfoTool

pytestmark = pytest.mark.unit


class _FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


_ASSEMBLY = {
    "assembly_name": "GRCh38.p14",
    "assembly_accession": "GCA_000001405.29",
    "assembly_date": "2013-12",
    "default_coord_system_version": "GRCh38",
    "coord_system_versions": ["GRCh38", "GRCh37"],
    "genebuild_method": "full_genebuild",
    "genebuild_last_geneset_update": "2024-10",
    "genebuild_initial_release_date": "2014-07",
    "genebuild_start_date": "2014-01-Ensembl",
    "golden_path": 3099734149,
    "karyotype": ["1", "2"],
    "top_level_region": [
        {"name": "1", "length": 248956422, "coord_system": "chromosome"},
        {"name": "2", "length": 242193529, "coord_system": "chromosome"},
        {"name": "KI270728.1", "length": 1872759, "coord_system": "scaffold"},
    ],
}

_SPECIES = {
    "species": [
        {
            "name": "homo_sapiens",
            "display_name": "Human",
            "common_name": "human",
            "taxon_id": "9606",
            "assembly": "GRCh38",
            "accession": "GCA_000001405.29",
            "division": "EnsemblVertebrates",
            "strain": None,
            "strain_collection": None,
            "groups": ["core", "variation"],
            "release": 116,
            "aliases": ["hsapiens", "hsap", "9606", "human"],
        },
        {
            "name": "laticauda_laticaudata",
            "display_name": "Blue-ringed sea krait",
            "common_name": "blue-ringed sea krait",
            "taxon_id": "8630",
            "assembly": "latLat_1.0",
            "accession": "GCA_004320025.1",
            "division": "EnsemblVertebrates",
            "strain": None,
            "strain_collection": None,
            "groups": ["core", "rnaseq"],
            "release": 116,
            "aliases": [],
        },
    ]
}


def _run(endpoint, payload, arguments):
    cfg = {
        "name": f"Ensembl_get_{endpoint}_info",
        "type": "EnsemblInfoTool",
        "fields": {"endpoint": endpoint},
        "parameter": {"type": "object", "properties": {}},
    }
    tool = EnsemblInfoTool(cfg)
    with patch(
        "tooluniverse.ensembl_info_tool.requests.get",
        return_value=_FakeResponse(payload),
    ):
        return tool.run(arguments)


def test_assembly_reports_the_coordinate_system_version():
    """default_coord_system_version reaches the caller, distinct from name."""
    data = _run("assembly", _ASSEMBLY, {"species": "homo_sapiens"})["data"]
    assert data["default_coord_system_version"] == "GRCh38"
    # It must not be confused with the patch-level assembly name.
    assert data["assembly_name"] == "GRCh38.p14"


def test_assembly_reports_full_genebuild_provenance():
    """Both remaining genebuild dates are surfaced."""
    data = _run("assembly", _ASSEMBLY, {"species": "homo_sapiens"})["data"]
    assert data["genebuild_initial_release_date"] == "2014-07"
    assert data["genebuild_start_date"] == "2014-01-Ensembl"


def test_species_rows_carry_their_aliases():
    """aliases reach the caller on the rows that have them."""
    data = _run("species", _SPECIES, {})["data"]
    rows = {r["name"]: r for r in data["species"]}
    assert rows["homo_sapiens"]["aliases"] == ["hsapiens", "hsap", "9606", "human"]
    # A species with no aliases still has the key, as an empty list.
    assert rows["laticauda_laticaudata"]["aliases"] == []
