"""RCSB entry and non-polymer entity weights say that they are kilodaltons.

RCSB's own GraphQL schema documents ``rcsb_entry_info.molecular_weight`` and
``rcsb_nonpolymer_entity.formula_weight`` as "molecular mass (KDa)", while
``chem_comp.formula_weight`` is in daltons. Measured live: 4HHB answers 64.74
(64.74 kDa), its heme entity 0.616 (616.5 Da), and the same wrapper's
chemical-component lookup answers 507.181 for ATP -- daltons. Under the bare
names ``molecular_weight`` and ``formula_weight`` the two sets of numbers are
a thousandfold apart with nothing saying so.
``RCSBGraphQL_get_structure_summary`` already names the unit; these two did
not.

HTTP is mocked.
"""

import json
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.rcsb_data_tool import RCSBDataTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parents[2] / "src" / "tooluniverse" / "data" / "rcsb_data_tools.json"
)


def _config(name: str) -> Dict[str, Any]:
    configs = {item["name"]: item for item in json.loads(CONFIG_PATH.read_text())}
    return configs[name]


def _ok(payload: Dict[str, Any]) -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def test_entry_molecular_weight_is_named_in_kilodaltons():
    payload = {
        "rcsb_id": "4HHB",
        "struct": {"title": "HAEMOGLOBIN"},
        "exptl": [{"method": "X-RAY DIFFRACTION"}],
        "rcsb_entry_info": {"molecular_weight": 64.74},
        "rcsb_accession_info": {},
    }
    tool = RCSBDataTool(_config("RCSBData_get_entry"))
    with patch("tooluniverse.rcsb_data_tool.requests.get", return_value=_ok(payload)):
        result = tool.run({"pdb_id": "4HHB"})

    assert result["status"] == "success"
    assert result["data"]["molecular_weight_kda"] == 64.74
    assert "molecular_weight" not in result["data"]


def test_nonpolymer_formula_weight_is_given_in_both_units():
    payload = {
        "rcsb_id": "4HHB_3",
        "rcsb_nonpolymer_entity": {
            "formula_weight": 0.616,
            "pdbx_description": "PROTOPORPHYRIN IX CONTAINING FE",
            "pdbx_number_of_molecules": 4,
        },
        "rcsb_nonpolymer_entity_container_identifiers": {
            "auth_asym_ids": ["A", "B", "C", "D"],
            "nonpolymer_comp_id": "HEM",
        },
    }
    tool = RCSBDataTool(_config("RCSBData_get_nonpolymer_entity"))
    with patch("tooluniverse.rcsb_data_tool.requests.get", return_value=_ok(payload)):
        result = tool.run({"pdb_id": "4HHB", "entity_id": "3"})

    assert result["status"] == "success"
    data = result["data"]
    assert data["formula_weight_kda"] == 0.616
    assert data["formula_weight_da"] == 616.0
    assert "formula_weight" not in data


def test_declared_schemas_use_the_unit_bearing_names():
    entry_props = _config("RCSBData_get_entry")["return_schema"]["oneOf"][0][
        "properties"
    ]
    assert "molecular_weight_kda" in entry_props
    assert "molecular_weight" not in entry_props

    ligand_props = _config("RCSBData_get_nonpolymer_entity")["return_schema"]["oneOf"][
        0
    ]["properties"]
    assert "formula_weight_kda" in ligand_props
    assert "formula_weight_da" in ligand_props
    assert "formula_weight" not in ligand_props
