"""Guard: TopDB evidence records carry the PubMed reference they are cited from.

TopDB answers each experimental observation with an `Exp.@attributes.Ref`
holding the PubMed id of the paper that reported it (e.g. 10926528, the
rhodopsin crystal-structure paper). The wrapper read the observation's
location, start, end, type and subtype but dropped that reference -- so an
evidence record said where a residue sits and what assay placed it there, but
not the article needed to cite or check the assignment, which is exactly what
a tool promising "the experimental evidence supporting the assignment" exists
to surface. This is mocked so it stays deterministic and offline.
"""

import pytest

import tooluniverse.membrane_topology_tool as mt
from tooluniverse.membrane_topology_tool import TopDBTool

pytestmark = pytest.mark.unit

# A trimmed TopDB /entry/<id>.json response: two experimental observations on
# one region, each cited from a different PubMed id.
_ENTRY = {
    "@attributes": {"ID": "OPSD_BOVIN", "type": "Alpha_Polytopic"},
    "Name": "Rhodopsin",
    "Topology": {
        "Reliability": "99.5",
        "Numtm": {"@attributes": {"Count": "7"}},
        "Regions": {
            "Region": [
                {"@attributes": {"Begin": "1", "End": "38", "Loc": "Outside"}},
                {"@attributes": {"Begin": "39", "End": "63", "Loc": "Membrane"}},
            ]
        },
    },
    "Experiments": {
        "Region": [
            {
                "@attributes": {"Begin": "2", "End": "2", "Loc": "Outside"},
                "Exp": {
                    "@attributes": {"Ref": "468821"},
                    "Type": "PostTransMod",
                    "Subtype": "NGlyc",
                },
            },
            {
                "@attributes": {"Begin": "2", "End": "2", "Loc": "Outside"},
                "Exp": {
                    "@attributes": {"Ref": "10926528"},
                    "Type": "Structure",
                    "Subtype": "PDBTM",
                },
            },
        ]
    },
}


class _FakeResponse:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return _ENTRY


def test_each_evidence_record_carries_its_pubmed_reference(monkeypatch):
    monkeypatch.setattr(mt.requests, "get", lambda *a, **k: _FakeResponse())

    tool = TopDBTool(
        {
            "name": "TopDB_get_topology",
            "type": "TopDBTool",
            "fields": {"operation": "get_topology"},
            "parameter": {},
        }
    )
    result = tool.run({"identifier": "P02699"})
    assert result["status"] == "success"
    evidence = result["data"]["experimental_evidence"]
    assert len(evidence) == 2

    # The reference is present on every record and matches the Exp Ref, in order.
    assert "reference_pubmed" in evidence[0]
    assert [e["reference_pubmed"] for e in evidence] == ["468821", "10926528"]
    # And the fields it already carried are untouched.
    assert evidence[0]["experiment_subtype"] == "NGlyc"
