"""Unit tests for the PanelApp Australia and MARRVEL DIOPT ortholog tools.

Network is mocked: every requests.get is monkeypatched to canned JSON, so these
run offline and pin the response shape / operation-injection contract.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.marrvel_tool import MARRVELDioptOrthologTool
from tooluniverse.panelapp_australia_tool import PanelAppAustraliaTool

pytestmark = pytest.mark.unit


def _resp(payload, status_code=200):
    r = MagicMock(status_code=status_code)
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


def _au_tool(operation):
    return PanelAppAustraliaTool(
        {
            "name": f"PanelAppAustralia_{operation}",
            "type": "PanelAppAustraliaTool",
            "fields": {"operation": operation, "timeout": 30},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def test_au_search_filters_client_side():
    """Search filters panels client-side by substring."""
    page = {
        "count": 2,
        "next": None,
        "results": [
            {"id": 203, "name": "Mitochondrial disease", "disease_group": "Metabolic"},
            {"id": 9, "name": "Epilepsy", "disease_group": "Neurology"},
        ],
    }
    with patch(
        "tooluniverse.panelapp_australia_tool.requests.get",
        return_value=_resp(page),
    ):
        # operation deliberately omitted -- the class reads it, the framework
        # injects it in production; here we pass the arg the tool expects.
        out = _au_tool("search_panels").run(
            {"operation": "search_panels", "search": "mitochondrial"}
        )
    assert out["status"] == "success"
    assert out["data"]["count"] == 1
    assert out["data"]["results"][0]["id"] == 203


def test_au_get_panel_passes_through_record():
    """get_panel returns the full panel record verbatim."""
    panel = {
        "id": 203,
        "name": "Mitochondrial disease",
        "genes": [{"entity_name": "AARS2"}],
    }
    with patch(
        "tooluniverse.panelapp_australia_tool.requests.get",
        return_value=_resp(panel),
    ):
        out = _au_tool("get_panel").run({"operation": "get_panel", "panel_id": 203})
    assert out["status"] == "success"
    assert out["data"]["genes"][0]["entity_name"] == "AARS2"


def test_au_get_panel_404_is_error_not_raise():
    """A 404 becomes an error dict, never an exception."""
    with patch(
        "tooluniverse.panelapp_australia_tool.requests.get",
        return_value=_resp({}, status_code=404),
    ):
        out = _au_tool("get_panel").run({"operation": "get_panel", "panel_id": 999999})
    assert out["status"] == "error"
    assert "404" in out["error"]


def test_au_get_gene_panels_shape():
    """get_gene_panels returns per-panel memberships with confidence."""
    payload = {
        "count": 1,
        "results": [
            {
                "entity_name": "PINK1",
                "confidence_level": "3",
                "mode_of_inheritance": "BIALLELIC",
                "panel": {"id": 26, "name": "Early-onset Parkinson disease"},
            }
        ],
    }
    with patch(
        "tooluniverse.panelapp_australia_tool.requests.get",
        return_value=_resp(payload),
    ):
        out = _au_tool("get_gene_panels").run(
            {"operation": "get_gene_panels", "gene_symbol": "PINK1"}
        )
    assert out["status"] == "success"
    assert out["data"]["count"] == 1
    assert out["data"]["results"][0]["panel"]["id"] == 26


def _diopt_tool():
    return MARRVELDioptOrthologTool(
        {
            "name": "MARRVEL_get_diopt_orthologs",
            "type": "MARRVELDioptOrthologTool",
            "fields": {"timeout": 30},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def test_diopt_by_entrez_id_normalizes_orthologs():
    """DIOPT orthologs are normalized with phenotypes and GO counted."""
    orthologs = [
        {
            "entrezId1": 1080,
            "taxonId1": 9606,
            "score": 10,
            "confidence": "high",
            "bestScore": True,
            "bestScoreRev": True,
            "gene1": {"entrezId": 1080, "symbol": "CFTR"},
            "gene2": {
                "entrezId": 3771877,
                "symbol": "Mdr50",
                "uniprotKBId": "Q9VXY0",
                "phenotypes": [
                    {
                        "id": "FBcv:0000354",
                        "evidence": "inferred",
                        "ontology": {"id": "FBcv:0000354", "name": "lethal"},
                    }
                ],
                "impcPhenotypes": [],
                "gos": [{"goId": "GO:0005524"}],
            },
        }
    ]
    with patch(
        "tooluniverse.marrvel_tool.requests.get",
        return_value=_resp(orthologs),
    ):
        out = _diopt_tool().run({"entrez_id": 1080})
    assert out["status"] == "success"
    assert out["data"]["ortholog_count"] == 1
    o = out["data"]["orthologs"][0]
    assert o["diopt_score"] == 10
    assert o["confidence"] == "high"
    assert o["phenotype_count"] == 1
    assert o["phenotypes"][0]["name"] == "lethal"
    assert o["go_term_count"] == 1  # GO counted, not dumped


def test_diopt_empty_list_is_success_zero():
    """An unknown gene yields success with zero orthologs."""
    with patch(
        "tooluniverse.marrvel_tool.requests.get",
        return_value=_resp([]),
    ):
        out = _diopt_tool().run({"entrez_id": 999999999})
    assert out["status"] == "success"
    assert out["data"]["ortholog_count"] == 0


def test_diopt_bad_entrez_id_is_error():
    """A non-integer entrez_id returns an error dict."""
    out = _diopt_tool().run({"entrez_id": "not-an-int"})
    assert out["status"] == "error"


def test_diopt_requires_an_identifier():
    """Calling with no symbol or entrez_id returns an error."""
    out = _diopt_tool().run({})
    assert out["status"] == "error"
