"""G2P and PanelApp panels: whole gene lists, records one page at a time.

Measured 2026-12-24: the G2P API took 739 s to send the DD panel, the monthly
file 1.6 s; PanelApp's intellectual disability panel is 2.9 MB.
"""

import gzip
import json
from unittest.mock import patch

import pytest
import requests

from tooluniverse.gene2phenotype_tool import G2PPanelTool
from tooluniverse.panelapp_tool import PanelAppGetPanelTool, PanelAppSearchTool

pytestmark = pytest.mark.unit

ROOT = "/G2P_data_downloads/"
CSV = (
    "g2p id,gene symbol,disease name,confidence\n"
    "G2P1,HMX1,oculoauricular syndrome,definitive\n"
    "G2P2,SCN1A,Dravet syndrome,definitive\n"
    "G2P3,ABC1,something,limited\n"
)


def _response(body, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = body if isinstance(body, bytes) else body.encode()
    response.headers["content-type"] = "application/json"
    return response


def _ftp(_session, _method, url, **_kwargs):
    path = url.split(ROOT)[1]
    if path == "":
        return _response('<a href="2026_10_28/">x</a><a href="2026_11_28/">x</a>')
    if path == "2026_11_28/":
        return _response(
            '<a href="DDG2P_2026-11-28.csv.gz">x</a>'
            '<a href="DDG2P_2026-11-28.csv.gz.md5">x</a>'
            '<a href="allG2P_2026-11-28.csv.gz">x</a>'
        )
    assert path == "2026_11_28/DDG2P_2026-11-28.csv.gz"
    return _response(gzip.compress(CSV.encode()))


def _g2p(**arguments):
    with patch("tooluniverse.gene2phenotype_tool.request_with_retry", _ftp):
        return G2PPanelTool({"name": "G2P_download_panel"}).run(arguments)


def test_the_newest_release_file_is_read_and_paged():
    result = _g2p(panel="dd", limit=1, offset=1)
    assert [r["g2p id"] for r in result["data"]] == ["G2P2"]
    metadata = result["metadata"]
    assert metadata["release_date"] == "2026-11-28"
    assert metadata["total_results"] == 3
    assert metadata["next_offset"] == 2
    assert metadata["genes"] == ["ABC1", "HMX1", "SCN1A"]


def test_records_are_filtered_by_confidence_and_gene():
    assert len(_g2p(panel="DD", confidence="definitive")["data"]) == 2
    assert _g2p(panel="DD", gene_symbol="scn1a")["data"][0]["g2p id"] == "G2P2"


def test_an_unknown_panel_lists_the_panels():
    result = _g2p(panel="Heart")
    assert result["status"] == "error"
    assert "Panels: DD." in result["error"]


def _panel(session, *_args, **_kwargs):
    genes = [
        {"entity_name": f"G{i}", "confidence_level": "3" if i < 4 else "1"}
        for i in range(6)
    ]
    return _response(json.dumps({"id": 285, "genes": genes, "regions": [], "strs": []}))


def _panelapp(**arguments):
    config = {
        "name": "PanelApp_get_panel",
        "parameter": {"properties": {"panel_id": {"type": "integer"}}},
        "fields": {"endpoint": "https://panelapp.example/panels/{panel_id}/"},
    }
    with patch("tooluniverse.base_rest_tool.request_with_retry", _panel):
        return PanelAppGetPanelTool(config).run({"panel_id": 285, **arguments})


def test_a_large_panel_is_paged_and_its_gene_list_is_whole():
    result = _panelapp(confidence_level=3, limit=2, offset=2)
    assert [g["entity_name"] for g in result["data"]["genes"]] == ["G2", "G3"]
    metadata = result["metadata"]
    assert metadata["genes_in_panel"] == 6
    assert metadata["total_results"] == 4
    assert metadata["has_more"] is False
    assert metadata["genes_by_confidence"] == {
        "green": ["G0", "G1", "G2", "G3"],
        "red": ["G4", "G5"],
    }


def test_the_panel_listing_is_read_once(monkeypatch):
    monkeypatch.setattr(PanelAppSearchTool, "_listing", (0.0, []))
    tool = PanelAppSearchTool({"name": "PanelApp_search_panels", "fields": {}})
    calls = []

    def get(url, **_kwargs):
        calls.append(url)
        return _response(json.dumps({"results": [{"name": "Epilepsy"}], "next": None}))

    monkeypatch.setattr(tool.session, "get", get)
    assert tool.run({"search": "epilepsy"})["data"]["count"] == 1
    assert tool.run({"search": "epilepsy"})["data"]["count"] == 1
    assert len(calls) == 1
