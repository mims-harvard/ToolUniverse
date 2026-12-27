"""Guard: Pharos bioactivity tools surface each activity's provenance, and
Pharos_get_target_ligands discloses the pActivity scale its sibling does.

Pharos/TCRD's ``LigandActivity`` carries the literature provenance of every
measured bioactivity -- a ``reference`` citation string and ``pubs.pmid`` --
and both ``Pharos_get_target_ligands`` and ``Pharos_get_ligand_targets``
dropped them, so a caller got a bioactivity value with no way to cite it
(verified live for EGFR: staurosporine IC50 references J Med Chem 2017,
pmid 28482151).

Separately, every Pharos activity ``value`` is a pActivity (-log10 molar),
never nanomolar -- confirmed live: 122 sampled values all fell in 3.3-10.4.
``Pharos_get_ligand_targets`` already disclosed this; its sibling
``Pharos_get_target_ligands`` did not, so the same value read as a nM
concentration there.

Network is mocked; the tests pin both the GraphQL selections and the config.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.pharos_tool import PharosTool

pytestmark = pytest.mark.unit


def _resp(data):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {"data": data}
    r.raise_for_status.return_value = None
    return r


_ACTIVITY = {
    "type": "IC50",
    "moa": None,
    "value": 9.54,
    "reference": "J Med Chem, (2017) 60:11:4636",
    "pubs": [{"pmid": "28482151"}],
}

_TARGET_LIGANDS = {
    "target": {
        "sym": "EGFR",
        "tdl": "Tclin",
        "fam": "Kinase",
        "ligandCounts": [{"name": "ligand", "value": 100}],
        "ligands": [
            {
                "ligid": "4UXS9UGRZQTR",
                "name": "staurosporine",
                "isdrug": False,
                "synonyms": [],
                "activities": [_ACTIVITY],
            }
        ],
    }
}

_LIGAND_TARGETS = {
    "ligand": {
        "name": "staurosporine",
        "isdrug": False,
        "smiles": "C",
        "targetCount": 1,
        "activities": [{**_ACTIVITY, "target": {"sym": "EGFR", "tdl": "Tclin", "fam": "Kinase"}}],
    }
}


def _tool(op):
    return PharosTool({"name": f"Pharos_{op}", "type": "PharosTool", "fields": {"operation": op}})


def test_target_ligands_query_requests_provenance_and_ligid():
    """The ligand page must carry ligid and each activity its reference/pmids."""
    with patch("tooluniverse.pharos_tool.requests.post") as post:
        post.return_value = _resp(_TARGET_LIGANDS)
        _tool("get_target_ligands").run({"gene": "EGFR", "top": 3})

    query = post.call_args.kwargs["json"]["query"]
    assert "reference" in query
    assert "pubs" in query
    assert "ligid" in query


def test_ligand_targets_query_requests_provenance():
    """Each recorded activity must carry its reference and pmids."""
    with patch("tooluniverse.pharos_tool.requests.post") as post:
        post.return_value = _resp(_LIGAND_TARGETS)
        _tool("get_ligand_targets").run({"ligid": "staurosporine"})

    query = post.call_args.kwargs["json"]["query"]
    assert "reference" in query
    assert "pubs" in query


def test_target_ligands_output_surfaces_provenance():
    """reference and pmids reach the caller on a target-ligands activity."""
    with patch("tooluniverse.pharos_tool.requests.post", return_value=_resp(_TARGET_LIGANDS)):
        out = _tool("get_target_ligands").run({"gene": "EGFR", "top": 3})

    act = out["data"]["ligands"][0]["activities"][0]
    assert act["reference"] == "J Med Chem, (2017) 60:11:4636"
    assert act["pubs"][0]["pmid"] == "28482151"
    assert out["data"]["ligands"][0]["ligid"] == "4UXS9UGRZQTR"


def test_ligand_targets_output_surfaces_provenance():
    """reference and pmids reach the caller on a ligand-targets activity."""
    with patch("tooluniverse.pharos_tool.requests.post", return_value=_resp(_LIGAND_TARGETS)):
        out = _tool("get_ligand_targets").run({"ligid": "staurosporine"})

    act = out["data"]["activities"][0]
    assert act["reference"] == "J Med Chem, (2017) 60:11:4636"
    assert act["pubs"][0]["pmid"] == "28482151"


def _cfg(name):
    from importlib.resources import files

    data = json.loads((files("tooluniverse.data") / "pharos_tools.json").read_text())
    return next(t for t in data if t["name"] == name)


def test_target_ligands_config_documents_pactivity_and_provenance():
    """The thin sibling must now disclose the pActivity scale and provenance."""
    cfg = _cfg("Pharos_get_target_ligands")
    assert "pActivity" in cfg["description"]

    props = cfg["return_schema"]["oneOf"][0]["properties"]
    lig_item = props["ligands"]["items"]["properties"]
    assert "ligid" in lig_item
    act_item = lig_item["activities"]["items"]["properties"]
    assert "reference" in act_item
    assert "pubs" in act_item
    assert "pActivity" in act_item["value"]["description"]
    assert "NOT nanomolar" in act_item["value"]["description"]


def test_ligand_targets_config_documents_provenance():
    """get_ligand_targets activities must document reference and pmids."""
    cfg = _cfg("Pharos_get_ligand_targets")
    act_item = cfg["return_schema"]["oneOf"][0]["properties"]["activities"]["items"][
        "properties"
    ]
    assert "reference" in act_item
    assert "pubs" in act_item
