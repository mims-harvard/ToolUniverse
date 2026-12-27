"""ZINC tool migrated from retired zinc15.docking.org to ZINC22 / CartBlanche22.

The old zinc15 endpoints now serve a bot-verification HTML wall (HTTP 200 +
HTML, no JSON). ZincTool now targets https://cartblanche22.docking.org:

- get_compound / get_purchasable -> GET /substance/{id}.json
- search_by_smiles -> SmallWorld, see
  test_zinc_structure_search_answers_on_smallworld.py: CartBlanche's own
  structure search answers SUCCESS with an empty hit list for every SMILES
- search_compounds (name) / search_by_properties -> unsupported by CartBlanche,
  return a clean {status: error, ...}

These tests mock the HTTP session so they run offline and assert the parsing
of each migrated operation.
"""

import unittest
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.unit


def _tool():
    from tooluniverse.zinc_tool import ZincTool

    return ZincTool({"name": "ZINC_test", "type": "ZincTool", "parameter": {}})


# Trimmed real /substance/ZINC000000000053.json (aspirin) response shape.
_SUBSTANCE_BODY = {
    "smiles": "CC(=O)Oc1ccccc1C(=O)O",
    "mol_formula": "C9H8O4",
    "zinc_id": "ZINC000000000053",
    "rings": 1,
    "hetero_atoms": 4,
    "db": "zinc20",
    "tranche_details": {
        "heavy_atoms": 13,
        "logp": 1.31,
        "mwt": 180.159,
        "inchi": "InChI=1S/C9H8O4/c1-6(10)13-8-5-3-2-4-7(8)9(11)12/h2-5H,1H3,(H,11,12)",
        "inchikey": "BSYNRYMUTXBXSQ-UHFFFAOYSA-N",
    },
    "catalogs": [
        {
            "catalog_name": "Nanjing Norris Pharm",
            "price": 240,
            "purchase": 1,
            "quantity": 10,
            "shipping": "6 weeks",
            "supplier_code": "NSTH-D20428",
            "unit": "mg",
            "url": None,
        },
        {
            "catalog_name": "eMolecules Building Blocks",
            "price": 240,
            "purchase": 1,
            "quantity": 10,
            "shipping": "6 weeks",
            "supplier_code": "474821",
            "unit": "mg",
            "url": "https://orderbb.emolecules.com/search/",
        },
    ],
}


def _json_response(body, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = body
    resp.text = str(body)
    return resp


class TestZincCartBlanche(unittest.TestCase):
    def test_get_compound_parse(self):
        tool = _tool()
        tool.session = MagicMock()
        tool.session.get.return_value = _json_response(_SUBSTANCE_BODY)

        out = tool.run({"operation": "get_compound", "zinc_id": "ZINC000000000053"})

        self.assertEqual(out["status"], "success")
        data = out["data"]
        self.assertEqual(data["zinc_id"], "ZINC000000000053")
        self.assertEqual(data["smiles"], "CC(=O)Oc1ccccc1C(=O)O")
        self.assertEqual(data["formula"], "C9H8O4")
        self.assertEqual(data["mwt"], 180.159)
        self.assertEqual(data["logp"], 1.31)
        self.assertEqual(data["heavy_atoms"], 13)
        self.assertEqual(data["inchikey"], "BSYNRYMUTXBXSQ-UHFFFAOYSA-N")
        self.assertEqual(data["database"], "zinc20")
        self.assertEqual(data["n_catalogs"], 2)
        # Hits the CartBlanche substance endpoint.
        called_url = tool.session.get.call_args[0][0]
        self.assertIn("cartblanche22.docking.org/substance/", called_url)

    def test_get_purchasable_catalogs_parse(self):
        tool = _tool()
        tool.session = MagicMock()
        tool.session.get.return_value = _json_response(_SUBSTANCE_BODY)

        out = tool.run({"operation": "get_purchasable", "zinc_id": "ZINC000000000053"})

        self.assertEqual(out["status"], "success")
        data = out["data"]
        self.assertEqual(data["vendor_count"], 2)
        first = data["vendors"][0]
        self.assertEqual(first["catalog_name"], "Nanjing Norris Pharm")
        self.assertEqual(first["supplier_code"], "NSTH-D20428")
        self.assertEqual(first["price"], 240)
        self.assertEqual(first["unit"], "mg")
        self.assertTrue(first["purchasable"])

    def test_get_compound_not_found(self):
        tool = _tool()
        tool.session = MagicMock()
        tool.session.get.return_value = _json_response(
            {"error": "not found"}, status_code=404
        )

        out = tool.run({"operation": "get_compound", "zinc_id": "ZINC999999999999"})

        self.assertEqual(out["status"], "error")
        self.assertIn("not found", out["error"].lower())

    def test_search_compounds_unsupported(self):
        tool = _tool()
        out = tool.run({"operation": "search_compounds", "query": "aspirin"})

        self.assertEqual(out["status"], "error")
        self.assertIn("not supported", out["error"].lower())
        self.assertIn("search_by_smiles", out["error"])

    def test_search_by_properties_unsupported(self):
        tool = _tool()
        out = tool.run({"operation": "search_by_properties", "mwt_max": 500})

        self.assertEqual(out["status"], "error")
        self.assertIn("not supported", out["error"].lower())
        self.assertIn("search_by_smiles", out["error"])

    def test_unknown_operation(self):
        tool = _tool()
        out = tool.run({"operation": "bogus"})

        self.assertEqual(out["status"], "error")
        self.assertIn("available_operations", out)

    def test_missing_operation(self):
        tool = _tool()
        out = tool.run({})

        self.assertEqual(out["status"], "error")


if __name__ == "__main__":
    unittest.main()
