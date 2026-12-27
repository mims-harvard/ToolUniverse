"""Rhea_get_reaction dropped the Reactome and EcoCyc cross-references.

Rhea exposes reaction cross-references to KEGG, MetaCyc, Reactome and EcoCyc
through the same TSV ``reaction-xref(<DB>)`` column mechanism. The wrapper
requested only KEGG and MetaCyc, so a reaction's links to its Reactome pathway
and its EcoCyc metabolic reaction were silently dropped -- even though they are
populated for real reactions (RHEA:16169 -> Reactome:R-HSA-70606.5,
EcoCyc:GLUTAMINESYN-RXN) and are the same shape as the two the tool kept.

This guard mocks the two Rhea HTTP calls with the live RHEA:16169 response and
fails on the pre-fix wrapper, which asked for neither column.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.rhea_reaction_tool import RheaReactionTool

pytestmark = pytest.mark.unit

# Live RHEA:16169 (glutamine synthetase) JSON body.
_JSON_BODY = {
    "results": [
        {
            "id": "16169",
            "equation": "ATP + L-glutamate + NH4(+) = ADP + L-glutamine "
            "+ H(+) + phosphate",
            "htmlequation": '<span class="participant">'
            '<a data-molid="chebi:30616">ATP</a></span> = '
            '<span class="participant">'
            '<a data-molid="chebi:456216">ADP</a></span>',
            "status": "approved",
            "balanced": True,
            "transport": False,
            "comment": "",
        }
    ]
}

# TSV with every column the fixed wrapper requests; Reactome and EcoCyc
# populated as they are live for this reaction.
_TSV_BODY = (
    "Reaction identifier\tEquation\tEC number\tEnzymes\tPubMed\t"
    "Cross-reference (KEGG)\tCross-reference (MetaCyc)\t"
    "Cross-reference (Reactome)\tCross-reference (EcoCyc)\n"
    "RHEA:16169\tATP + L-glutamate...\tEC:6.3.1.2\t12\t1357201\t"
    "KEGG:R00253\tMetaCyc:GLUTAMINESYN-RXN\t"
    "Reactome:R-HSA-70606.5\tEcoCyc:GLUTAMINESYN-RXN\n"
)


def _fake_get(url, params=None, timeout=None):
    resp = MagicMock(status_code=200)
    resp.raise_for_status.return_value = None
    if (params or {}).get("format") == "json":
        resp.json.return_value = _JSON_BODY
    else:
        resp.text = _TSV_BODY
    return resp


def _run():
    tool = RheaReactionTool({"name": "x", "fields": {"endpoint": "get_reaction"}})
    with patch("tooluniverse.rhea_reaction_tool.requests.get", side_effect=_fake_get):
        return tool.run({"rhea_id": "16169"})


def test_reactome_and_ecocyc_xrefs_are_surfaced():
    data = _run()["data"]
    assert data["reactome_xrefs"] == ["Reactome:R-HSA-70606.5"]
    assert data["ecocyc_xrefs"] == ["EcoCyc:GLUTAMINESYN-RXN"]


def test_kegg_and_metacyc_still_surfaced():
    """The two cross-references the tool already carried are undisturbed."""
    data = _run()["data"]
    assert data["kegg_xrefs"] == ["KEGG:R00253"]
    assert data["metacyc_xrefs"] == ["MetaCyc:GLUTAMINESYN-RXN"]


def test_tsv_column_request_includes_reactome_and_ecocyc():
    """The columns are actually requested upstream (not fabricated locally)."""
    captured = {}

    def capture(url, params=None, timeout=None):
        if (params or {}).get("format") == "tsv":
            captured["columns"] = params["columns"]
        return _fake_get(url, params, timeout)

    tool = RheaReactionTool({"name": "x", "fields": {"endpoint": "get_reaction"}})
    with patch("tooluniverse.rhea_reaction_tool.requests.get", side_effect=capture):
        tool.run({"rhea_id": "16169"})
    assert "reaction-xref(Reactome)" in captured["columns"]
    assert "reaction-xref(EcoCyc)" in captured["columns"]
