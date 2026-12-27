"""KEGG detail records must not drop whole upstream sections.

KEGG_get_drug / _disease / _network / _variant used hand-written line loops
that recognised a subset of a record's sections and silently dropped the rest.
Measured live before the fix:

- D01441 (imatinib) dropped CLASS ('BCR-ABL inhibitor'), REMARK (ATC code
  L01EA01), METABOLISM ('Enzyme: CYP3A4 [HSA:1576]') and INTERACTION -- core
  drug pharmacology for a tool named KEGG_get_drug.
- H00004 dropped NETWORK (nt06276), the perturbed-network id a sibling
  handler's own comment assumes KEGG_get_disease surfaces.
- N00151 dropped TYPE ('Reference') and the REFERENCE block.
- hsa_var:673v1 dropped the REFERENCE block.

Each handler makes exactly one KEGG GET, so these feed a canned flat-file
record through a patched ``requests.get`` and require the dropped sections to
reach the caller. They fail on the pre-fix loop, which never emits the fields.
"""

from unittest.mock import patch

import pytest

from tooluniverse import kegg_ext_tool
from tooluniverse.kegg_ext_tool import KEGGExtTool

pytestmark = pytest.mark.unit


class _FakeResp:
    def __init__(self, text):
        self.text = text
        self.status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        import json

        return json.loads(self.text)


_DRUG = """ENTRY       D01441                      Drug
NAME        Imatinib mesylate (USP)
FORMULA     C29H31N7O. CH4O3S
CLASS       Antineoplastic
             DG01918  Tyrosine kinase inhibitor
              DG03161  BCR-ABL inhibitor
REMARK      Therapeutic category: 4291
            ATC code: L01EA01
            Chemical structure group: DG00710
EFFICACY    Antineoplastic, Tyrosine kinase inhibitor
TARGET      BCR-ABL [HSA:25]
METABOLISM  Enzyme: CYP3A4 [HSA:1576]
INTERACTION
DBLINKS     CAS: 220127-57-1
///
"""

_DISEASE = """ENTRY       H00004                      Disease
NAME        Chronic myeloid leukemia
CATEGORY    Hematopoietic and lymphoid cell
DIS_PATHWAY hsa05220  Chronic myeloid leukemia
NETWORK     nt06276 Chronic myeloid leukemia
GENE        BCR-ABL (translocation) [HSA:25]
///
"""

_NETWORK = """ENTRY       N00151                      Network
NAME        Mutation-activated KIT to RAS-ERK signaling pathway
DEFINITION  KIT* -> GRB2 -> SOS -> RAS -> RAF -> MEK -> ERK
TYPE        Reference
CLASS       nt06516 TNF signaling
REFERENCE   PMID:22119011
///
"""

_VARIANT = """ENTRY       hsa_var:673v1               Variant
NAME        BRAF v1
TYPE        Gain of function
GENE        673  BRAF
ORGANISM    hsa  Homo sapiens
VARIATION   mutation V600E
            ClinVar: 13961
            COSF: 1234
            OmimVar: 164757.0001
REFERENCE   PMID:16557281
///
"""


def _run(endpoint, args, text):
    tool = KEGGExtTool(
        {"name": "x", "type": "KEGGExtTool", "fields": {"endpoint": endpoint}}
    )
    with patch.object(kegg_ext_tool.requests, "get", return_value=_FakeResp(text)):
        return tool.run(args)["data"]


def test_drug_keeps_class_atc_metabolism():
    d = _run("get_drug", {"drug_id": "D01441"}, _DRUG)
    assert any("BCR-ABL inhibitor" in line for line in d["drug_class"])
    assert d["atc_codes"] == ["L01EA01"]
    assert d["metabolism"] == ["Enzyme: CYP3A4 [HSA:1576]"]
    assert "CLASS" in d["raw_fields"] and "METABOLISM" in d["raw_fields"]


def test_disease_keeps_network():
    d = _run("get_disease", {"disease_id": "H00004"}, _DISEASE)
    assert d["networks"] == ["nt06276 Chronic myeloid leukemia"]


def test_network_keeps_type_and_references():
    d = _run("get_network", {"network_id": "N00151"}, _NETWORK)
    assert d["type"] == "Reference"
    assert d["references"] == ["PMID:22119011"]


def test_variant_keeps_references_and_extra_xrefs():
    d = _run("get_variant", {"variant_id": "hsa_var:673v1"}, _VARIANT)
    assert d["references"] == ["PMID:16557281"]
    var = d["variations"][0]
    assert var["cosmic_fusion"] == ["1234"]
    assert var["omim_variant"] == ["164757.0001"]
