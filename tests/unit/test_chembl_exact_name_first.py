"""ChEMBL molecule name search must rank the exact-name drug first.

Regression (Feature-DecB-1): ChEMBL REST returns name-search results ordered
by ascending molecule_chembl_id, not by match quality. query="omeprazole"
put OMEPRAZOLE SULFONE (CHEMBL1344, a metabolite) at index 0 and the real
drug OMEPRAZOLE (CHEMBL1503) at index 1, so a caller taking molecules[0]
silently got the wrong structure (and fed a sulfone SMILES downstream). The
tool now promotes exact pref_name (then exact synonym) matches to the front
with a stable sort that preserves ChEMBL's native order within each group.
"""

from unittest.mock import patch

import pytest

from tooluniverse import chem_tool
from tooluniverse.chem_tool import ChEMBLRESTTool

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _seed_molecule_filter_fields():
    """Serve /molecule's filter list locally so this file stays offline."""
    chem_tool._CHEMBL_FILTER_FIELDS["molecule"] = {
        "pref_name",
        "molecule_chembl_id",
        "molecule_type",
    }
    yield
    chem_tool._CHEMBL_FILTER_FIELDS.clear()


def _tool():
    return ChEMBLRESTTool(
        {
            "name": "ChEMBL_search_molecules",
            "type": "ChEMBLRESTTool",
            "fields": {"endpoint": "/molecule.json"},
            "parameter": {"type": "object", "properties": {}},
        }
    )


class _Resp:
    def __init__(self, payload):
        self._payload = payload
        self.url = "https://www.ebi.ac.uk/chembl/api/data/molecule.json"

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


# ChEMBL's native order for query="omeprazole": ascending molecule_chembl_id,
# so the sulfone metabolite (lower id) comes before the parent drug.
_NATIVE_ORDER = {
    "molecules": [
        {
            "molecule_chembl_id": "CHEMBL1344",
            "pref_name": "OMEPRAZOLE SULFONE",
            "molecule_synonyms": [],
        },
        {
            "molecule_chembl_id": "CHEMBL1503",
            "pref_name": "OMEPRAZOLE",
            "molecule_synonyms": [],
        },
        {
            "molecule_chembl_id": "CHEMBL1567328",
            "pref_name": "OMEPRAZOLE MAGNESIUM",
            "molecule_synonyms": [],
        },
    ]
}


@pytest.mark.unit
def test_exact_pref_name_match_is_promoted_to_front():
    tool = _tool()
    resp = _Resp({k: [dict(m) for m in v] for k, v in _NATIVE_ORDER.items()})
    with patch("tooluniverse.chem_tool.request_with_retry", return_value=resp):
        result = tool.run({"query": "omeprazole"})

    molecules = result["data"]["molecules"]
    assert molecules[0]["molecule_chembl_id"] == "CHEMBL1503"
    assert molecules[0]["pref_name"] == "OMEPRAZOLE"
    # Non-exact rows keep ChEMBL's relative (ascending-id) order.
    assert [m["molecule_chembl_id"] for m in molecules[1:]] == [
        "CHEMBL1344",
        "CHEMBL1567328",
    ]
    assert "reordered" in result.get("metadata", {})


@pytest.mark.unit
def test_already_correct_order_is_left_unchanged():
    # query="clopidogrel" already returns CLOPIDOGREL at index 0 upstream;
    # the stable sort must not add a spurious reorder note.
    tool = _tool()
    payload = {
        "molecules": [
            {"molecule_chembl_id": "CHEMBL1771", "pref_name": "CLOPIDOGREL"},
            {
                "molecule_chembl_id": "CHEMBL1083385",
                "pref_name": "CLOPIDOGREL BISULFATE",
            },
        ]
    }
    resp = _Resp(payload)
    with patch("tooluniverse.chem_tool.request_with_retry", return_value=resp):
        result = tool.run({"query": "clopidogrel"})

    molecules = result["data"]["molecules"]
    assert molecules[0]["molecule_chembl_id"] == "CHEMBL1771"
    assert "reordered" not in result.get("metadata", {})


@pytest.mark.unit
def test_synonym_match_used_when_no_pref_name_match():
    tool = _tool()
    payload = {
        "molecules": [
            {
                "molecule_chembl_id": "CHEMBL100",
                "pref_name": "SOME OTHER DRUG",
                "molecule_synonyms": [],
            },
            {
                "molecule_chembl_id": "CHEMBL200",
                "pref_name": "BRANDED PRODUCT",
                "molecule_synonyms": [{"molecule_synonym": "Aspirin"}],
            },
        ]
    }
    resp = _Resp(payload)
    with patch("tooluniverse.chem_tool.request_with_retry", return_value=resp):
        result = tool.run({"query": "aspirin"})

    molecules = result["data"]["molecules"]
    assert molecules[0]["molecule_chembl_id"] == "CHEMBL200"
