"""OpenTree_get_mrca surfaces the MRCA node's own named taxon.

The Open Tree ``tree_of_life/mrca`` response carries the MRCA node's taxon
under ``mrca.taxon`` when the node maps to a named taxon (node_id like
"ott93302"). Only when the MRCA is an unnamed internal node (node_id like
"mrcaott83926ott84217") does the API omit ``mrca.taxon`` and instead report the
nearest named ancestor under the top-level ``nearest_taxon``.

The wrapper used to read ``nearest_taxon`` alone, so every MRCA that resolves
to a named taxon -- the common case, e.g. human + mouse -> Mammalia -- came
back with ``mrca_name``/``mrca_ott_id``/``mrca_rank`` all null while reporting
success. Measured live 2026-12-12: OTT IDs 770315 + 116236 returned
mrca_name=null, mrca_node_id="ott93302" before the fix.

Two secondary disclosures are guarded here too:
  - induced_subtree ``broken``: OTT IDs not monophyletic in the synthetic tree
    are placed at a surrogate node; dropping this let a remapped taxon pass as
    a clean placement.
  - match_names ``is_approximate_match`` / ``num_matches``: a fuzzy match was
    indistinguishable from an exact one, and an ambiguous name was silently
    reduced to its best match with no sign that alternatives existed.

HTTP is mocked.
"""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.opentree_tool import OpenTreeTool

pytestmark = pytest.mark.unit


def _tool(endpoint):
    return OpenTreeTool({"name": f"OpenTree_{endpoint}", "fields": {"endpoint": endpoint}})


def _resp(payload):
    resp = Mock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = payload
    return resp


# A named-taxon MRCA: the taxon is under mrca.taxon and there is NO
# nearest_taxon key (exactly the shape the live API returns for 770315+116236).
_NAMED_MRCA = {
    "mrca": {
        "node_id": "ott93302",
        "num_tips": 2385875,
        "taxon": {
            "name": "cellular organisms",
            "ott_id": 93302,
            "rank": "no rank",
            "unique_name": "cellular organisms",
        },
    },
    "synth_id": "opentree15.1",
}

# An unnamed-node MRCA: no mrca.taxon, the answer is the nearest named ancestor.
_UNNAMED_MRCA = {
    "mrca": {"node_id": "mrcaott83926ott84217", "num_tips": 19},
    "nearest_taxon": {"name": "Homininae", "ott_id": 312031, "rank": "subfamily"},
}


def test_named_taxon_mrca_is_not_null():
    with patch("tooluniverse.opentree_tool.requests.post", return_value=_resp(_NAMED_MRCA)):
        result = _tool("mrca").run({"ott_ids": "770315,116236"})
    assert result["status"] == "success"
    data = result["data"]
    # The whole point: these were all null before the fix.
    assert data["mrca_name"] == "cellular organisms"
    assert data["mrca_ott_id"] == 93302
    assert data["mrca_rank"] == "no rank"
    assert data["mrca_is_named_node"] is True


def test_unnamed_node_mrca_still_reports_nearest_named_ancestor():
    with patch("tooluniverse.opentree_tool.requests.post", return_value=_resp(_UNNAMED_MRCA)):
        result = _tool("mrca").run({"ott_ids": "770315,417950"})
    data = result["data"]
    assert data["mrca_name"] == "Homininae"
    assert data["mrca_ott_id"] == 312031
    assert data["mrca_is_named_node"] is False


def test_induced_subtree_discloses_broken_taxa():
    payload = {
        "newick": "(a,b);",
        "supporting_studies": ["ot_123"],
        "broken": {"ott5678": "mrcaott1ott2"},
    }
    with patch("tooluniverse.opentree_tool.requests.post", return_value=_resp(payload)):
        result = _tool("induced_subtree").run({"ott_ids": "770315,417950"})
    assert result["data"]["broken"] == {"ott5678": "mrcaott1ott2"}
    assert result["metadata"]["num_broken"] == 1


def test_match_names_flags_approximate_and_ambiguous_matches():
    payload = {
        "context": "Animals",
        "results": [
            {
                "name": "Homo sapien",
                "matches": [
                    {
                        "search_string": "homo sapien",
                        "matched_name": "Homo sapiens",
                        "is_approximate_match": True,
                        "is_synonym": False,
                        "score": 0.9,
                        "nomenclature_code": "ICZN",
                        "taxon": {"ott_id": 770315, "rank": "species"},
                    },
                    {
                        "search_string": "homo sapien",
                        "matched_name": "Homo sapiens neanderthalensis",
                        "taxon": {"ott_id": 4954195, "rank": "subspecies"},
                    },
                ],
            }
        ],
    }
    with patch("tooluniverse.opentree_tool.requests.post", return_value=_resp(payload)):
        result = _tool("match_names").run({"names": "Homo sapien"})
    row = result["data"][0]
    assert row["is_approximate_match"] is True
    assert row["rank"] == "species"
    assert row["num_matches"] == 2
