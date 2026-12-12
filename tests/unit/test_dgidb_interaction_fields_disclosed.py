"""Guard: DGIdb_get_drug_gene_interactions surfaces the substance of an
interaction, not just drug / type / source.

DGIdb's ``Interaction`` GraphQL type carries fields that ARE the substance of
a drug-gene interaction, and the wrapper's query requested none of them, so
every interaction came back without them (verified live against
https://dgidb.org/api/graphql):

* ``interactionScore`` -- DGIdb's own relevance/confidence score, the number
  it ranks interactions by. Present on every PDCD1 interaction (n=69).
* ``interactionTypes.directionality`` -- INHIBITORY / ACTIVATING. The tool's
  description promises "interaction types"; directionality is a field OF the
  interaction type, and dropping it left a caller unable to tell an inhibitor
  from an activator.
* ``interactionAttributes`` -- mechanism of action, direct vs indirect,
  endogenous drug (populated on 235/329 EGFR interactions live).
* ``publications.pmid`` -- the literature provenance for the interaction
  (78/329 EGFR, 178/255 BRAF live); an assertion with no reference cannot be
  cited.

These tests mock the network and pin both the GraphQL selection and the
surfaced output, so a regression that quietly drops a field is caught offline.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.dgidb_tool import DGIdbTool

pytestmark = pytest.mark.unit


_CONFIG = {
    "name": "DGIdb_get_drug_gene_interactions",
    "type": "DGIdbTool",
    "fields": {"operation": "interactions"},
}

# Shape copied from the live response for genes(names:["PDCD1"]).
_PDCD1_INTERACTION = {
    "interactionScore": 0.6785903556355699,
    "drug": {
        "name": "PROLGOLIMAB",
        "conceptId": "iuphar.ligand:12991",
        "approved": False,
    },
    "interactionTypes": [{"type": "antibody", "directionality": "INHIBITORY"}],
    "interactionAttributes": [
        {"name": "Direct Interaction", "value": "false"},
        {"name": "Mechanism of Action", "value": "Binding"},
    ],
    "publications": [{"pmid": 28482151}],
    "sources": [{"fullName": "Guide to Pharmacology"}],
}

_DATA = {"genes": {"nodes": [{"name": "PDCD1", "longName": "programmed cell death 1",
                              "interactions": [_PDCD1_INTERACTION]}]}}


def _tool():
    return DGIdbTool(dict(_CONFIG))


def _resp(data):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {"data": data}
    r.raise_for_status.return_value = None
    return r


def test_query_requests_the_interaction_substance_fields():
    """The selection must ask for the fields the description now promises."""
    with patch("tooluniverse.dgidb_tool.requests.post") as post:
        post.return_value = _resp(_DATA)
        _tool().run({"genes": ["PDCD1"]})

    query = post.call_args.kwargs["json"]["query"]
    assert "interactionScore" in query
    assert "directionality" in query
    assert "interactionAttributes" in query
    assert "publications" in query


def test_output_surfaces_score_direction_mechanism_and_pmid():
    """Score, directionality, mechanism attributes and PMIDs reach the caller."""
    with patch("tooluniverse.dgidb_tool.requests.post", return_value=_resp(_DATA)):
        out = _tool().run({"genes": ["PDCD1"]})

    assert out["status"] == "success"
    interaction = out["data"]["genes"]["nodes"][0]["interactions"][0]

    assert interaction["interactionScore"] == pytest.approx(0.6785903556355699)
    assert interaction["interactionTypes"][0]["directionality"] == "INHIBITORY"
    attrs = {a["name"]: a["value"] for a in interaction["interactionAttributes"]}
    assert attrs["Mechanism of Action"] == "Binding"
    assert interaction["publications"][0]["pmid"] == 28482151
    assert interaction["drug"]["approved"] is False


def test_return_schema_documents_the_new_fields():
    """The contract the agent reads must list every newly surfaced field."""
    from importlib.resources import files

    data = json.loads(
        (files("tooluniverse.data") / "dgidb_tools.json").read_text()
    )
    cfg = next(t for t in data if t["name"] == "DGIdb_get_drug_gene_interactions")
    item = cfg["return_schema"]["properties"]["data"]["properties"]["genes"][
        "properties"
    ]["nodes"]["items"]["properties"]["interactions"]["items"]["properties"]
    for field in (
        "interactionScore",
        "interactionTypes",
        "interactionAttributes",
        "publications",
    ):
        assert field in item
    # directionality is documented inside interactionTypes.items.
    assert "directionality" in item["interactionTypes"]["items"]["properties"]
