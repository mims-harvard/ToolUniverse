"""PDBeSearch_get_compound surfaces the compound record's own fields.

PDBeSearch_get_compound is a detail tool -- the record it is named after is a
PDB chemical component. The PDBe compound/summary payload carries, besides the
name/formula/weight/InChI/SMILES the wrapper already returned, the compound's
synonyms (ChEMBL/DrugBank/...), its computed physicochemical properties, its
external cross-references (BRENDA, ClinicalTrials, ...), its formal charge, its
related stereoisomers, and its release status including whether the code has
been superseded by another.

Measured live 2026-12-12: ATP carries 9 synonyms, 35 cross_links, a
phys_chem_properties object and formal_charge 0; all were dropped, and the
tool's description had been trimmed to match the thin output. An obsolete
ligand code was reported with no sign it had been superseded.

HTTP is mocked.
"""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.pdbe_search_tool import PDBeSearchTool

pytestmark = pytest.mark.unit


def _tool():
    return PDBeSearchTool(
        {
            "name": "PDBeSearch_get_compound",
            "fields": {"endpoint_type": "get_compound"},
        }
    )


def _resp(payload):
    resp = Mock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = payload
    return resp


_ATP = {
    "ATP": [
        {
            "name": "ADENOSINE-5'-TRIPHOSPHATE",
            "formula": "C10 H16 N5 O13 P3",
            "weight": 507.181,
            "compound_type": "NON-POLYMER",
            "inchi": "InChI=1S/...",
            "inchi_key": "ZKHQWZAMYRWXGA-KQYNXXCUSA-N",
            "formal_charge": 0,
            "release_status": "REL",
            "superseded_by": None,
            "synonyms": [
                {"origin": "ChEMBL", "value": "Adenosine 5'-triphosphoric acid"},
                {"origin": "DrugBank", "value": "Striadyne"},
            ],
            "phys_chem_properties": {"crippen_clog_p": -2.438, "num_hbd": 7},
            "cross_links": [{"resource": "BRENDA", "resource_id": "12415"}],
            "stereoisomers": [{"chem_comp_id": "HEJ"}],
            "smiles": [{"name": "O=P(O)(O)..."}],
            "systematic_names": [{"name": "adenosine 5'-(tetrahydrogen triphosphate)"}],
        }
    ]
}


def test_compound_surfaces_synonyms_and_cross_links():
    with patch("tooluniverse.pdbe_search_tool.requests.get", return_value=_resp(_ATP)):
        result = _tool().run({"compound_id": "ATP"})
    d = result["data"]
    assert result["status"] == "success"
    assert len(d["synonyms"]) == 2
    assert d["synonyms"][0]["origin"] == "ChEMBL"
    assert d["cross_links"][0]["resource"] == "BRENDA"
    assert d["phys_chem_properties"]["crippen_clog_p"] == -2.438
    assert d["formal_charge"] == 0
    assert d["stereoisomers"] == [{"chem_comp_id": "HEJ"}]


def test_compound_discloses_release_status_and_supersession():
    payload = {
        "OLD": [
            {
                "name": "obsolete ligand",
                "release_status": "OBS",
                "superseded_by": "NEW",
            }
        ]
    }
    with patch("tooluniverse.pdbe_search_tool.requests.get", return_value=_resp(payload)):
        result = _tool().run({"compound_id": "OLD"})
    d = result["data"]
    assert d["release_status"] == "OBS"
    assert d["superseded_by"] == "NEW"


def test_null_list_fields_normalise_to_empty_list():
    # The API returns null for these where a compound has none.
    payload = {"NAG": [{"name": "x", "cross_links": None, "synonyms": None}]}
    with patch("tooluniverse.pdbe_search_tool.requests.get", return_value=_resp(payload)):
        result = _tool().run({"compound_id": "NAG"})
    d = result["data"]
    assert d["cross_links"] == []
    assert d["synonyms"] == []
