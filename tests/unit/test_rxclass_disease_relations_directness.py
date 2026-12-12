"""Guard: the reverse (disease-class -> drugs) branch of
RxClass_get_disease_relations must surface the per-member DIRECT/INDIRECT
membership flag and the source ids that RxClass returns in ``nodeAttr``.

Before the fix the reverse branch read only rxcui/name/tty/rela, so a drug that
``may_treat`` a DESCENDANT disease class (INDIRECT) arrived indistinguishable
from one that treats the queried disease (DIRECT) -- 5 of the 42 may_treat
Asthma (D001249) ingredients are INDIRECT. The sibling get_class_members
operation already surfaces these fields; the reverse branch did not.
"""

from unittest.mock import MagicMock, patch

from tooluniverse.rxclass_tool import RxClassTool


def _member(rxcui, name, relation):
    return {
        "minConcept": {"rxcui": rxcui, "name": name, "tty": "IN"},
        "nodeAttr": [
            {"attrName": "SourceId", "attrValue": rxcui},
            {"attrName": "SourceName", "attrValue": name},
            {"attrName": "Relation", "attrValue": relation},
            {
                "attrName": "SourceUrl",
                "attrValue": f"https://rxnav.nlm.nih.gov/id/rxnorm/{rxcui}",
            },
        ],
    }


def _reverse_response():
    response = MagicMock()
    response.json.return_value = {
        "drugMemberGroup": {
            "drugMember": [
                _member("10368", "terbutaline", "DIRECT"),
                _member("5521", "halothane", "INDIRECT"),
            ]
        }
    }
    response.raise_for_status.return_value = None
    return response


@patch("tooluniverse.rxclass_tool.requests.get", return_value=_reverse_response())
def test_reverse_disease_relations_surface_directness_and_source(_get):
    tool = RxClassTool(
        {
            "name": "RxClass_get_disease_relations",
            "fields": {"operation": "get_disease_relations"},
        }
    )
    result = tool.run({"class_id": "D001249", "rela": "may_treat", "ttys": "IN"})

    rows = result["data"]
    assert len(rows) == 2

    by_name = {row["name"]: row for row in rows}

    # The DIRECT/INDIRECT distinction must reach the caller, not be dropped.
    assert by_name["terbutaline"]["relation"] == "DIRECT"
    assert by_name["halothane"]["relation"] == "INDIRECT"

    # An INDIRECT member relates to a descendant disease class; previously it
    # was indistinguishable from a direct treatment of the queried disease.
    indirect = [row for row in rows if row["relation"] == "INDIRECT"]
    assert [row["name"] for row in indirect] == ["halothane"]

    # Source identifiers from nodeAttr must also survive.
    terbutaline = by_name["terbutaline"]
    assert terbutaline["source_id"] == "10368"
    assert terbutaline["source_name"] == "terbutaline"
    assert terbutaline["source_url"] == ("https://rxnav.nlm.nih.gov/id/rxnorm/10368")
