"""A ZINC compound lookup waits longer than the structure search does.

CartBlanche's /substance/{id}.json is usually under a second and sometimes is
not. Measured 2026-12-28 on ZINC000000000053, twelve requests one minute
apart: ten took 0.67-0.77 s, the eleventh took 29.4 s and the twelfth 15.4 s,
all returning the same 93,404-byte record. The tool gave every request 30 s,
so the 29.4 s answer was within a second of being thrown away as a timeout.

Only the substance lookup gets the longer budget. SmallWorld ends a long
structure search itself after a few seconds -- the measured searches finish in
about 6 s and report search_complete false when SmallWorld stopped early -- so
waiting longer there buys nothing and only delays the answer it already has.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

import tooluniverse
from tooluniverse.zinc_tool import ZincTool

_CONFIGS = json.loads(
    (
        Path(tooluniverse.__file__).resolve().parent / "data" / "zinc_tools.json"
    ).read_text()
)
_BY_NAME = {tool["name"]: tool for tool in _CONFIGS}

# Trimmed from the real /substance/ZINC000000000053.json answer (aspirin),
# which carries 451 catalog entries.
SUBSTANCE = {
    "zinc_id": "ZINC000000000053",
    "smiles": "CC(=O)Oc1ccccc1C(=O)O",
    "mol_formula": "C9H8O4",
    "hetero_atoms": 4,
    "rings": 1,
    "db": "zinc20",
    "tranche_details": {
        "mwt": 180.158,
        "logp": 1.31,
        "heavy_atoms": 13,
        "inchikey": "BSYNRYMUTXBXSQ-UHFFFAOYSA-N",
        "inchi": "InChI=1S/C9H8O4/c1-6(10)13-8-5-3-2-4-7(8)9(11)12/h2-5H,1H3,(H,11,12)",
    },
    "catalogs": [
        {
            "catalog_name": "mcule",
            "supplier_code": "MCULE-1234567890",
            "price": "100.0",
            "quantity": "1",
            "unit": "mg",
            "shipping": "2 weeks",
            "purchase": True,
            "url": "https://mcule.com/MCULE-1234567890",
        }
    ],
}


def _tool(name):
    return ZincTool(_BY_NAME[name])


def _ok(payload):
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    return response


def test_a_compound_lookup_is_given_more_than_thirty_seconds():
    tool = _tool("ZINC_get_compound")
    with patch.object(tool.session, "get", return_value=_ok(SUBSTANCE)) as get:
        result = tool.run({"operation": "get_compound", "zinc_id": "ZINC000000000053"})

    assert result["status"] == "success"
    assert result["data"]["mwt"] == 180.158
    # 29.4 s was measured for this exact record; 30 s was the whole budget.
    assert get.call_args.kwargs["timeout"] > 30
    assert get.call_args.kwargs["timeout"] == tool.substance_timeout


def test_the_vendor_list_waits_just_as_long():
    tool = _tool("ZINC_get_purchasable")
    with patch.object(tool.session, "get", return_value=_ok(SUBSTANCE)) as get:
        result = tool.run(
            {"operation": "get_purchasable", "zinc_id": "ZINC000000000053"}
        )

    assert result["data"]["vendor_count"] == 1
    assert get.call_args.kwargs["timeout"] == tool.substance_timeout


def test_the_structure_search_keeps_the_shorter_budget():
    tool = _tool("ZINC_search_by_smiles")
    maps = _ok({"ZINC20-All-25Q2.smi.anon": {"name": "ZINC20-All", "numEntries": 1}})
    with patch.object(tool.session, "get", return_value=maps) as get:
        tool.run({"operation": "search_by_smiles", "smiles": "c1ccccc1"})

    # SmallWorld's own map listing and search stay on the 30 s budget.
    assert all(call.kwargs.get("timeout") == 30 for call in get.call_args_list)
    assert tool.timeout == 30


def test_a_timeout_says_how_long_it_waited_and_that_it_is_an_outage():
    tool = _tool("ZINC_get_compound")
    with patch.object(tool.session, "get", side_effect=requests.exceptions.Timeout):
        result = tool.run({"operation": "get_compound", "zinc_id": "ZINC000000000053"})

    assert result["status"] == "error"
    assert str(tool.substance_timeout) in result["error"]
    assert "outage" in result["error"]
    # Never a claim about the compound itself.
    assert "not found" not in result["error"]


def test_a_silent_smallworld_is_still_an_error_not_an_empty_hit_list():
    tool = _tool("ZINC_search_by_smiles")
    with patch.object(tool.session, "get", side_effect=requests.exceptions.Timeout):
        result = tool.run({"operation": "search_by_smiles", "smiles": "c1ccccc1"})

    # The search path answers for itself before run()'s handler is reached;
    # what matters is that a silent service is never reported as no hits.
    assert result["status"] == "error"
    assert "did not list its databases" in result["error"]
    assert "data" not in result


def test_both_lookup_descriptions_say_how_long_they_may_wait():
    for name in ("ZINC_get_compound", "ZINC_get_purchasable"):
        description = _BY_NAME[name]["description"]
        assert "120 s" in description, name
        assert "outage" in description, name
