"""A SIFTS chain mapping names the chain in both of the PDB's namings.

PDBe SIFTS gives each mapping an author chain (``chain_id``), a label chain
(``struct_asym_id``) and the entity it belongs to. The PDB-to-UniProt wrapper
kept only the author chain. They differ: measured live,
``mappings/uniprot/1tup`` maps author chains A/B/C of entity 3 to label asym
C/D/E, so a caller who carried "A" to a label-keyed endpoint -- most of PDBe's
graph API, and RCSB's polymer entity instances -- addressed another chain or
none. The same tool's SCOP method already reported all three.

HTTP is mocked.
"""

import json
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.pdbe_sifts_tool import PDBeSIFTSTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "pdbe_sifts_tools.json"
)

PAYLOAD = {
    "1tup": {
        "UniProt": {
            "P04637": {
                "identifier": "P53_HUMAN",
                "mappings": [
                    {
                        "entity_id": 3,
                        "chain_id": "A",
                        "struct_asym_id": "C",
                        "unp_start": 94,
                        "unp_end": 312,
                        "start": {"residue_number": 1, "author_residue_number": 94},
                        "end": {"residue_number": 219, "author_residue_number": None},
                        "identity": 1.0,
                        "coverage": 0.557,
                    },
                    {
                        "entity_id": 3,
                        "chain_id": "B",
                        "struct_asym_id": "D",
                        "unp_start": 94,
                        "unp_end": 312,
                        "start": {"residue_number": 1, "author_residue_number": None},
                        "end": {"residue_number": 219, "author_residue_number": None},
                        "identity": 1.0,
                        "coverage": 0.557,
                    },
                ],
            }
        }
    }
}


def _config(name: str) -> Dict[str, Any]:
    configs = {item["name"]: item for item in json.loads(CONFIG_PATH.read_text())}
    return configs[name]


def _ok() -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = PAYLOAD
    response.raise_for_status.return_value = None
    return response


def _mappings() -> Any:
    tool = PDBeSIFTSTool(_config("PDBeSIFTS_get_pdb_to_uniprot"))
    with patch("tooluniverse.pdbe_sifts_tool.requests.get", return_value=_ok()):
        result = tool.run({"pdb_id": "1tup"})
    assert result["status"] == "success"
    return result["data"]["proteins"][0]["chain_mappings"]


def test_author_and_label_chain_ids_are_both_reported():
    pairs = [(item.get("chain_id"), item.get("struct_asym_id")) for item in _mappings()]
    assert pairs == [("A", "C"), ("B", "D")]


def test_the_entity_the_chain_belongs_to_is_reported():
    assert [item.get("entity_id") for item in _mappings()] == [3, 3]


def test_the_declared_schema_names_both_chain_ids():
    properties = _config("PDBeSIFTS_get_pdb_to_uniprot")["return_schema"]["oneOf"][0][
        "properties"
    ]["proteins"]["items"]["properties"]["chain_mappings"]["items"]["properties"]
    assert "struct_asym_id" in properties
    assert "entity_id" in properties
