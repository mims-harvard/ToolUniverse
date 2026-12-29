"""gather_drug_profile answered differently for one molecule's two spellings.

Measured live on 2026-12-29 against this tree, identity section only::

    {"drug": "aspirin"}  -> pubchem_cid 2244, rxcui "1191",
                            sources_queried [chembl, opentargets, pubchem, rxnorm]
    {"drug": "CHEMBL25"} -> pubchem_cid null, rxcui null,
                            sources_queried [chembl]
                            sources_skipped [
                              "pubchem: a ChEMBL id was supplied, so no name was
                               available to look up a PubChem CID; ...",
                              "rxnorm: ... no name was available to look up an RxCUI"]

The reason given was not true: ChEMBL's own record for CHEMBL25 carries
pref_name "ASPIRIN", and the profile reads that record anyway. The tool's
parameter documentation also states that "the three identifier lookups always
run, because query.chembl_id, query.pubchem_cid and query.rxcui are always
returned", which the ChEMBL-id path did not do.

The ChEMBL record is now read first when a ChEMBL id is supplied, its
pref_name drives the PubChem and RxNorm lookups, and the record is carried
forward so ChEMBL is not asked for it twice. Where ChEMBL holds no preferred
name the lookups are still skipped, now with the real reason.
"""

import pytest

from tooluniverse.compound_drug_profile_tool import CompoundDrugProfileTool

pytestmark = pytest.mark.unit

MOLECULE = {
    "molecule_chembl_id": "CHEMBL25",
    "pref_name": "ASPIRIN",
    "molecule_type": "Small molecule",
    "first_approval": 1950,
}


def _tool():
    return CompoundDrugProfileTool(
        {
            "name": "gather_drug_profile",
            "type": "CompoundDrugProfileTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _recorder(molecule=MOLECULE, cid=2244, rxcui="1191"):
    """A `call` stand-in that records what was asked of which source."""
    seen = []

    def call(source, name, args, **_kw):
        seen.append((name, dict(args)))
        if name == "ChEMBL_get_molecule":
            return {"status": "success", "data": molecule} if molecule else None
        if name == "PubChem_get_CID_by_compound_name":
            if cid is None:
                return None
            return {"status": "success", "data": {"IdentifierList": {"CID": [cid]}}}
        if name == "RxNorm_find_rxcui":
            if rxcui is None:
                return None
            return {"status": "success", "data": {"primary_rxcui": rxcui}}
        raise AssertionError(f"unexpected call to {name}")

    return call, seen


def test_a_chembl_id_resolves_the_cid_and_rxcui_too():
    call, seen = _recorder()
    resolved = _tool()._resolve(call, lambda *a: None, "CHEMBL25")
    assert resolved["chembl_id"] == "CHEMBL25"
    assert resolved["resolved_name"] == "ASPIRIN"
    assert resolved["pubchem_cid"] == 2244
    assert resolved["rxcui"] == "1191"
    # The name it looked them up under is ChEMBL's own, not the raw input.
    asked = {name: args for name, args in seen}
    assert asked["PubChem_get_CID_by_compound_name"] == {"name": "ASPIRIN"}
    assert asked["RxNorm_find_rxcui"] == {"drug_name": "ASPIRIN"}


def test_no_source_is_skipped_for_want_of_a_name_that_exists():
    skipped = []
    call, _ = _recorder()
    _tool()._resolve(call, lambda s, r: skipped.append(f"{s}: {r}"), "CHEMBL25")
    assert skipped == []


def test_the_chembl_record_is_carried_forward_not_fetched_twice():
    call, seen = _recorder()
    resolved = _tool()._resolve(call, lambda *a: None, "CHEMBL25")
    assert resolved["_chembl"] == MOLECULE
    assert [name for name, _ in seen].count("ChEMBL_get_molecule") == 1


def test_a_molecule_chembl_has_no_name_for_says_so_truthfully():
    reasons = []
    call, seen = _recorder(molecule={"molecule_chembl_id": "CHEMBL6329"})
    resolved = _tool()._resolve(
        call, lambda s, r: reasons.append(f"{s}: {r}"), "CHEMBL6329"
    )
    assert resolved["pubchem_cid"] is None
    assert resolved["rxcui"] is None
    joined = " ".join(reasons)
    assert "no preferred name for CHEMBL6329" in joined
    # The old reason claimed no name was available because an id was supplied.
    assert "a ChEMBL id was supplied" not in joined
    # And it did not spend requests it had no name for.
    assert [name for name, _ in seen] == ["ChEMBL_get_molecule"]


def test_a_name_query_is_unchanged():
    """The name path must not start reading the ChEMBL record in _resolve."""
    responses = {
        "OpenTargets_get_drug_chembId_by_generic_name": {
            "status": "success",
            "data": {"search": {"hits": [{"id": "CHEMBL25", "name": "ASPIRIN"}]}},
        },
        "PubChem_get_CID_by_compound_name": {
            "status": "success",
            "data": {"IdentifierList": {"CID": [2244]}},
        },
        "RxNorm_find_rxcui": {"status": "success", "data": {"primary_rxcui": "1191"}},
    }
    seen = []

    def call(_source, name, _args, **_kw):
        seen.append(name)
        return responses[name]

    resolved = _tool()._resolve(call, lambda *a: None, "aspirin")
    assert resolved["chembl_id"] == "CHEMBL25"
    assert resolved["pubchem_cid"] == 2244
    assert resolved["rxcui"] == "1191"
    assert "_chembl" not in resolved
    assert "ChEMBL_get_molecule" not in seen
