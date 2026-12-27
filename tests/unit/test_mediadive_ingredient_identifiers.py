"""MediaDive_get_ingredient: carry every chemical-identifier namespace.

The ingredient endpoint returns BRENDA-Ligand and MetaCyc cross-references
alongside the KEGG/ChEBI/PubChem/CAS the tool already surfaced, plus a
density (same class as the surfaced mass/formula) and a complex_compound
flag (the ingredient-level parallel of the complex_medium that get_medium
returns). Ingredient 4, distilled water, carries MetaCyc "WATER",
density 1.00293 and complex_compound 0. The wrapper dropped all four,
undisclosed, under a tool whose stated job is an ingredient's chemical
identifiers.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.mediadive_tool import MediaDiveTool

pytestmark = pytest.mark.unit


def _config():
    with open("src/tooluniverse/data/mediadive_tools.json") as fh:
        return next(t for t in json.load(fh) if t["name"] == "MediaDive_get_ingredient")


def _run():
    # Mirrors the live ingredient/4 (distilled water) payload.
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "data": {
            "id": 4,
            "name": "Distilled water",
            "CAS-RN": "7732-18-5",
            "ChEBI": 15377,
            "KEGG-Compound": "C00001",
            "PubChem": 962,
            "BRENDA-Ligand": None,
            "MetaCyc": "WATER",
            "formula": "H2O",
            "mass": 18.0153,
            "density": 1.00293,
            "complex_compound": 0,
            "media": [1, 2, 3],
        }
    }
    with patch("tooluniverse.mediadive_tool.requests.get", return_value=response):
        return MediaDiveTool(_config()).run({"ingredient_id": 4})


def test_dropped_identifiers_and_properties_are_surfaced():
    """MetaCyc, density and complex_compound reach the caller with values."""
    data = _run()["data"]
    assert data["metacyc"] == "WATER"
    assert data["density"] == 1.00293
    assert data["complex_compound"] == 0
    # BRENDA is a real identifier namespace even when this ingredient is null.
    assert "brenda_ligand" in data


def test_return_schema_lists_the_new_fields():
    """The return_schema declares every field the wrapper now returns."""
    properties = _config()["return_schema"]["oneOf"][0]["properties"]
    for field in ("brenda_ligand", "metacyc", "density", "complex_compound"):
        assert field in properties
    assert set(_run()["data"]) <= set(properties)
