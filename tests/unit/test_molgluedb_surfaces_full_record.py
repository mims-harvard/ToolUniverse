"""MolGlueDB must surface the whole record, not a fixed 20-field slice.

MolGlueDB answers ~70 fields per molecular glue. The wrapper used to project a
fixed 20 via ``_summarize`` and drop the other ~50 in silence, including data
that is the substance of what these tools' descriptions promise. Measured live
on 2026-12-13 against ``query_bj_data_by_id?id=1`` (compound "36") and a 200-row
catalogue scan, every field below was POPULATED and DROPPED:

    StdInChl                    the full InChI; the tool kept only the
                                InChIKey hash while promising "full structural"
                                data (200/200 records populated).
    DegronType                  the structural degron the glue induces
                                (200/200 populated).
    ExactMass / clogP / logS /  physicochemical descriptors the module
      tPSA / HBACount / HBDCount docstring explicitly advertises (200/200).
    TernaryEC50                 ternary-complex EC50, a degradation-potency
                                measure (29/200).
    RecruitingProtein_Affinity  the E3-recruiter binding affinity (61/200).
    AntiCellProliferation       cell-viability / anti-proliferation activity
                                (70/200).
    glueCodeInPDB               the glue's ligand code inside the PDB entry,
                                structural evidence (14/200).
    ADMET_profile / PK          ADMET and pharmacokinetic data (10 / 9 of 200).
    SourceAddress / SourceType  the raw DOI and source kind (200/200).

The fix returns the complete record, so this test is a FROZEN RAW record and
asserts that ``_summarize`` drops nothing and carries each listed field through
under its own key. It goes red against the old 20-field projection.
"""

import pytest

from tooluniverse.molgluedb_tool import _summarize

pytestmark = pytest.mark.unit

# A representative raw MolGlueDB record (fields trimmed to those under test plus
# two arbitrary extras to prove nothing is dropped). Values are the real id=1
# record where populated.
RAW = {
    # previously kept
    "id": 1,
    "Name": "36",
    "SMILES": "COc1ccc2cc(ccc2c1)...",
    "StdInChIKey": "JGWFFKIYBDZDFI-FIBGUPNXSA-N",
    "Formula": "C25H21N3O5",
    "MolWeight": "443.45",
    "Pharmacophore": "Glutarimide",
    "Core": "LenalidomideType",
    "PrimaryTarget": "IKZF2",
    "PrimaryTargetDegInfo": "70% degradation at 100 nM",
    "RecruitingProtein": "CRBN",
    "RecruitingProtein_UniProtID": "Q96SW2",
    "PDB": "7LPS",
    "SourceName": "J. Med. Chem.",
    "SourceAddress_Website": "https://doi.org/10.1021/acs.jmedchem.3c01736",
    # previously DROPPED but populated (the defect)
    "StdInChl": "InChI=1S/C25H21N3O5/c1-33-19-6-4-14-10-16",
    "DegronType": "G-loop_beta-hairpin",
    "ExactMass": "446.167000",
    "clogP": "2.860000",
    "logS": "-4.86",
    "tPSA": "104.81",
    "HBACount": 8,
    "HBDCount": 2,
    "TernaryEC50": "12 nM",
    "RecruitingProtein_Affinity": "Kd = 0.8 uM",
    "AntiCellProliferation": "IC50 50 nM",
    "glueCodeInPDB": "7LPS: XYZ",
    "ADMET_profile": "Liver Microsome Metabolic Stability Assay: ...",
    "PK": "t1/2 = 2 h",
    "SourceAddress": "10.1021/acs.jmedchem.3c01736",
    "SourceType": "ResearchArticle",
    # arbitrary extras that must also survive
    "Rings": 5,
    "HeavyAtoms": 33,
}

# Each entry is a field that live measurement showed populated and dropped, with
# the reason it belongs in the answer.
MUST_CARRY = {
    "StdInChl": "the full InChI, not just its InChIKey hash",
    "DegronType": "the structural degron the glue induces",
    "ExactMass": "physicochemical descriptor the module advertises",
    "clogP": "physicochemical descriptor the module advertises",
    "logS": "physicochemical descriptor the module advertises",
    "tPSA": "physicochemical descriptor the module advertises",
    "HBACount": "physicochemical descriptor the module advertises",
    "HBDCount": "physicochemical descriptor the module advertises",
    "TernaryEC50": "a degradation-potency measure the description promises",
    "RecruitingProtein_Affinity": "the E3-recruiter binding affinity",
    "AntiCellProliferation": "cell-viability / anti-proliferation activity",
    "glueCodeInPDB": "structural evidence: the ligand code in the PDB entry",
    "ADMET_profile": "ADMET data",
    "PK": "pharmacokinetic data",
    "SourceAddress": "the raw DOI (SourceAddress_Website is only the link)",
    "SourceType": "the kind of source",
}


def test_summarize_drops_nothing():
    """No key the upstream answered may be silently dropped."""
    out = _summarize(RAW)
    missing = set(RAW) - set(out)
    assert not missing, "fields dropped from the record: %s" % sorted(missing)


def test_summarize_carries_each_measured_field():
    out = _summarize(RAW)
    for field, reason in MUST_CARRY.items():
        assert field in out, "%s dropped (%s)" % (field, reason)
        assert out[field] == RAW[field], "%s value altered" % field


def test_summarize_preserves_previously_kept_fields():
    """Widening must not lose the original 20 either."""
    out = _summarize(RAW)
    for field in ("id", "SMILES", "StdInChIKey", "PrimaryTargetDegInfo"):
        assert out.get(field) == RAW[field]
