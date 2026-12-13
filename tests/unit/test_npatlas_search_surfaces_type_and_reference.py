"""NPAtlas_search_compounds must surface the source kingdom and the reference.

NPAtlas describes itself as "structures, source organism, and references" and is
an atlas of *microbial* natural products. Every ``/compounds/basicSearch`` hit
carries ``original_type`` ('Fungus'/'Bacterium') and ``original_doi`` (the
first-report DOI), but the search projection dropped both on every hit, so a
caller could not tell a bacterial product from a fungal one, nor cite the hit,
without a second per-record call. These are the substance of a natural-products
record, present on 100% of live search hits, so the search list surfaces them.

The sibling ``/compound/{npaid}`` endpoint spells the same two facts differently
(``origin_organism.type`` and ``origin_reference.doi``); the shared projection
reads whichever shape it is handed, mirroring ``_organism_name``.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from jsonschema import validate

from tooluniverse.npatlas_tool import NPAtlasCompoundTool, NPAtlasSearchTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parents[2] / "src" / "tooluniverse" / "data" / "npatlas_tools.json"
)

# Field -> why it is the substance of a natural-products search hit, not furniture.
# Each is present on 100% of live search records (measured: penicillin, curvularide,
# formula=C19H37NO5), named in NPAtlas's own description, and was dropped before.
MEASURED_SEARCH_FIELDS = {
    "origin_type": "bacterial-vs-fungal source; NPAtlas is a microbial atlas",
    "origin_doi": "the first-report reference; a hit cannot be cited without it",
}


def _config(name):
    configs = json.loads(CONFIG_PATH.read_text())
    return next(c for c in configs if c["name"] == name)


def _post_response(payload):
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _get_response(payload):
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


# A /compounds/basicSearch hit: top-level original_type / original_doi strings.
SEARCH_HIT = {
    "id": 19568,
    "npaid": "NPA019568",
    "original_name": "Penicillinolide A",
    "mol_formula": "C14H24O5",
    "mol_weight": "272.3410",
    "exact_mass": "272.1624",
    "inchikey": "QEJBWCWBMPNCHV-GVXVVHGQSA-N",
    "smiles": "CCCCC[C@H]1C[C@@H](C(=O)C[C@H](CCC(=O)O1)O)O",
    "cluster_id": 16,
    "node_id": 16,
    "has_exclusions": False,
    "original_type": "Fungus",
    "original_organism": "Penicillium sp. SF-5292",
    "original_doi": "10.3390/md11114510",
}

# A /compound/{npaid} record: the same two facts under the nested shape.
COMPOUND_RECORD = {
    "id": 1,
    "npaid": "NPA000001",
    "original_name": "Curvularide B",
    "mol_formula": "C19H37NO5",
    "mol_weight": 359.5,
    "exact_mass": 359.267,
    "inchikey": "BZL",
    "inchi": "InChI=1S",
    "smiles": "CC",
    "origin_organism": {"genus": "Curvularia", "species": "geniculata", "type": "Fungus"},
    "origin_reference": {"title": "Paper", "doi": "10.1002/chem.201000652"},
    "synonyms": [],
    "external_ids": [],
}


def test_search_hits_surface_type_and_reference_from_search_shape():
    """Search hits carry origin_type/origin_doi from the flat search shape."""
    with patch(
        "tooluniverse.npatlas_tool.requests.post",
        return_value=_post_response([SEARCH_HIT]),
    ):
        result = NPAtlasSearchTool(_config("NPAtlas_search_compounds")).run(
            {"name": "penicillin", "limit": 3}
        )
    assert result["status"] == "success"
    hit = result["data"][0]
    for field, reason in MEASURED_SEARCH_FIELDS.items():
        assert field in hit, f"{field} missing ({reason})"
    assert hit["origin_type"] == "Fungus"
    assert hit["origin_doi"] == "10.3390/md11114510"
    validate(result["data"], _config("NPAtlas_search_compounds")["return_schema"])


def test_compound_projection_reads_the_nested_shape():
    """The compound tool reads the same facts from the nested record shape."""
    with patch(
        "tooluniverse.npatlas_tool.requests.get",
        return_value=_get_response(COMPOUND_RECORD),
    ):
        result = NPAtlasCompoundTool(_config("NPAtlas_get_compound")).run(
            {"npaid": "NPA000001"}
        )
    assert result["status"] == "success"
    data = result["data"]
    assert data["origin_type"] == "Fungus"
    assert data["origin_doi"] == "10.1002/chem.201000652"
    # The lossless record is still carried verbatim.
    assert data["source_record"] == COMPOUND_RECORD
    validate(data, _config("NPAtlas_get_compound")["return_schema"])
