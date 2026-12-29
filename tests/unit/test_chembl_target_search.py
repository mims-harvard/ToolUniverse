"""ChEMBL_search_targets finds a target by its gene symbol, and briefly.

"EGFR" returned six targets with EGFR somewhere in the name, VEGFR1 mRNA among
them, and not the EGFR protein (CHEMBL203); 335 KB, after up to 145 seconds.
"Gleevec" was not a drug at all.
"""

import json
from pathlib import Path

import pytest
import requests

from tooluniverse.chem_tool import ChEMBLRESTTool

pytestmark = pytest.mark.unit

SYNONYM = "target_components__target_component_synonyms__component_synonym__iexact"


def _target(chembl_id, name, kind="SINGLE PROTEIN", organism="Homo sapiens"):
    return {
        "target_chembl_id": chembl_id,
        "pref_name": name,
        "target_type": kind,
        "organism": organism,
    }


FAMILY = _target("CHEMBL2363049", "Epidermal growth factor receptor", "PROTEIN FAMILY")
MOUSE = _target("CHEMBL3608", "Epidermal growth factor receptor", organism="Mus")
HUMAN = _target("CHEMBL203", "Epidermal growth factor receptor")
FUSION = _target("CHEMBL4523747", "EGFR/PPP1CA", "PROTEIN-PROTEIN INTERACTION")
VEGFR = _target("CHEMBL4662970", "VEGFR1 mRNA", "NUCLEIC-ACID")


def _tool(name, endpoint, answer):
    """A tool whose requests are answered by ``answer(params)`` and recorded."""
    tool = ChEMBLRESTTool({"name": name, "fields": {"endpoint": endpoint}})
    tool._inert_filters = lambda params, url: []
    sent = []

    class Reply:
        status_code, headers, url = 200, {}, "u"

        def __init__(self, params):
            self.params = params

        def raise_for_status(self):
            pass

        def json(self):
            return answer(self.params)

    def request(method, url, params=None, **_):
        sent.append(params)
        return Reply(params)

    tool.session.request = request
    tool.session.get = lambda url, **kw: request("GET", url, **kw)
    return tool, sent


def _targets(params):
    if "target_chembl_id__in" in params:
        rows = [{"target_chembl_id": "CHEMBL203", "target_components": [1]}]
    elif SYNONYM in params:
        rows = [FAMILY, MOUSE, HUMAN, FUSION]
    else:
        rows = [FUSION, VEGFR]
    return {"targets": rows, "page_meta": {"total_count": len(rows)}}


def _search(**arguments):
    tool, sent = _tool("ChEMBL_search_targets", "/target.json", _targets)
    return tool.run({"pref_name__contains": "EGFR", **arguments}), sent


def test_the_protein_with_the_symbol_comes_first():
    result, sent = _search()
    ids = [t["target_chembl_id"] for t in result["data"]["targets"]]
    assert ids == [
        "CHEMBL203",
        "CHEMBL3608",
        "CHEMBL2363049",
        "CHEMBL4523747",
        "CHEMBL4662970",
    ]
    assert result["data"]["page_meta"]["total_count"] == 5
    assert all("target_components" not in p["only"] for p in sent)


def test_pages_do_not_overlap():
    first, _ = _search(limit=2)
    second, _ = _search(limit=2, offset=2)
    assert [t["target_chembl_id"] for t in first["data"]["targets"]] == [
        "CHEMBL203",
        "CHEMBL3608",
    ]
    assert [t["target_chembl_id"] for t in second["data"]["targets"]] == [
        "CHEMBL2363049",
        "CHEMBL4523747",
    ]


def test_other_fields_are_fetched_for_the_page_only():
    result, sent = _search(limit=1, fields=["target_components"])
    assert sent[-1]["target_chembl_id__in"] == "CHEMBL203"
    assert result["data"]["targets"][0]["target_components"] == [1]


def test_a_brand_name_finds_the_molecule():
    def molecules(params):
        found = "molecule_synonyms__molecule_synonym__iexact" in params
        rows = [{"molecule_chembl_id": "CHEMBL941"}] if found else []
        return {"molecules": rows, "page_meta": {"total_count": len(rows)}}

    tool, _ = _tool("ChEMBL_search_molecules", "/molecule.json", molecules)
    result = tool.run({"query": "Gleevec"})
    assert result["data"]["molecules"][0]["molecule_chembl_id"] == "CHEMBL941"
    assert "synonym" in result["metadata"]["note"]


def test_name_matches_beyond_the_first_thousand_are_reached():
    """ "kinase" is in 1,351 names; ChEMBL sends at most 1,000 at a time."""
    names = [_target(f"CHEMBL{i}", f"kinase {i}") for i in range(1351)]

    def answer(params):
        rows = [] if SYNONYM in params else names
        start = params.get("offset", 0)
        page = rows[start : start + params["limit"]]
        return {"targets": page, "page_meta": {"total_count": len(rows)}}

    tool, _ = _tool("ChEMBL_search_targets", "/target.json", answer)
    result = tool.run({"pref_name__contains": "kinase", "limit": 20, "offset": 1340})
    ids = [t["target_chembl_id"] for t in result["data"]["targets"]]
    assert ids == [f"CHEMBL{i}" for i in range(1340, 1351)]
    assert result["page_meta"]["total_count"] == 1351
    assert result["page_meta"]["next"] is None


def test_a_cut_answer_names_the_next_page():
    """page_meta.next is documented as null on the last page only."""
    result, _ = _search(limit=2, offset=2)
    assert result["page_meta"]["next"] == "offset=4"
    assert result["page_meta"]["previous"] == "offset=0"


def test_a_page_past_the_end_is_not_searched_as_a_synonym():
    """The name is known; only the page is empty."""

    def molecules(params):
        assert "molecule_synonyms__molecule_synonym__iexact" not in params
        return {"molecules": [], "page_meta": {"total_count": 3}}

    tool, _ = _tool("ChEMBL_search_molecules", "/molecule.json", molecules)
    result = tool.run({"query": "aspirin", "offset": 20})
    assert result["page_meta"]["total_count"] == 3


def test_a_failed_synonym_lookup_is_not_a_missing_drug():
    """A brand name is only among the synonyms, so that lookup decides."""

    def molecules(params):
        if "molecule_synonyms__molecule_synonym__iexact" in params:
            raise requests.ConnectionError("reset")
        return {"molecules": []}

    tool, _ = _tool("ChEMBL_get_drug_mechanisms", "/mechanism.json", molecules)
    result = tool.run({"drug_name": "Gleevec"})
    assert result["status"] == "error"
    assert "did not answer" in result["error"]


def test_mechanisms_say_which_molecule_the_name_led_to():
    """The rows carry ChEMBL ids only, not the name that was asked for."""

    def answer(params):
        if "molecule_synonyms__molecule_synonym__iexact" in params:
            return {
                "molecules": [
                    {
                        "molecule_chembl_id": "CHEMBL1642",
                        "pref_name": "IMATINIB MESYLATE",
                        "molecule_hierarchy": {"parent_chembl_id": "CHEMBL941"},
                        "molecule_synonyms": [{"molecule_synonym": "Gleevec"}],
                    }
                ]
            }
        if "pref_name__icontains" in params or "pref_name__iexact" in params:
            return {"molecules": []}
        return {"mechanisms": [{"mec_id": 304}], "page_meta": {"total_count": 1}}

    tool, _ = _tool("ChEMBL_get_drug_mechanisms", "/mechanism.json", answer)
    result = tool.run({"drug_name": "Gleevec"})
    assert result["metadata"]["resolved_molecule"] == {
        "drug_name": "Gleevec",
        "used": "CHEMBL941",
        "matched_molecule": "IMATINIB MESYLATE (CHEMBL1642)",
    }


def test_every_field_left_out_by_default_can_be_asked_for():
    """The short answer drops the two large lists; `fields` must accept them."""
    path = Path(__file__).parents[2] / "src/tooluniverse/data/chembl_tools.json"
    config = next(
        tool
        for tool in json.loads(path.read_text(encoding="utf-8"))
        if tool["name"] == "ChEMBL_search_targets"
    )
    target = config["return_schema"]["properties"]["data"]["properties"]["targets"]
    documented = set(target["items"]["properties"])
    assert documented <= set(
        config["parameter"]["properties"]["fields"]["items"]["enum"]
    )
    _, sent = _search()
    left_out = documented - set(sent[0]["only"].split(","))
    assert left_out == {"target_components", "cross_references"}
