"""Unit tests for the EBRAINS Human Brain Atlas (siibra-api) tool.

All network access is mocked; no live HTTP is performed.
"""

from unittest.mock import patch, MagicMock

import pytest
import requests

from tooluniverse.ebrains_atlas_tool import EBRAINSAtlasTool

pytestmark = pytest.mark.unit


def _tool(operation):
    return EBRAINSAtlasTool(
        {
            "name": f"EBRAINS_atlas_{operation}",
            "type": "EBRAINSAtlasTool",
            "fields": {"operation": operation},
        }
    )


def _mock_response(json_body, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_body
    resp.raise_for_status.return_value = None
    return resp


_PARCELLATIONS = {
    "items": [
        {
            "@id": "minds/core/parcellationatlas/v1.0.0/abc-300",
            "name": "Julich-Brain Cytoarchitectonic Atlas (v3.0.3)",
            "modality": "cytoarchitecture",
        }
    ],
    "total": 30,
    "page": 1,
    "size": 50,
    "pages": 1,
}

_REGIONS = {
    "items": [
        {"@id": "openminds/.../5cd", "name": "CA1 (Hippocampus)"},
        {"@id": "openminds/.../d83", "name": "CA2 (Hippocampus)"},
    ],
    "total": 2,
    "page": 1,
    "size": 50,
    "pages": 1,
}

_REGION = {
    "@type": "siibra-0.4/region",
    "@id": "openminds/.../5cd",
    "name": "CA1 (Hippocampus)",
    "hasAnnotation": {"displayColor": "#7d09a7"},
    "hasParent": [{"@id": "openminds/.../329"}],
}


def test_list_parcellations_success():
    """list_parcellations returns the parcellation envelope and forwards size."""
    tool = _tool("list_parcellations")
    with patch("tooluniverse.ebrains_atlas_tool.requests.get") as g:
        g.return_value = _mock_response(_PARCELLATIONS)
        out = tool.run({"size": 50})
    assert out["status"] == "success"
    assert out["data"]["total"] == 30
    assert out["data"]["items"][0]["name"].startswith("Julich-Brain")
    # size forwarded as a query param
    assert g.call_args.kwargs["params"]["size"] == 50


def test_search_regions_success():
    """search_regions forwards parcellation_id and find as query params."""
    tool = _tool("search_regions")
    with patch("tooluniverse.ebrains_atlas_tool.requests.get") as g:
        g.return_value = _mock_response(_REGIONS)
        out = tool.run(
            {
                "parcellation_id": "minds/core/parcellationatlas/v1.0.0/abc-300",
                "find": "hippocampus",
            }
        )
    assert out["status"] == "success"
    assert len(out["data"]["items"]) == 2
    params = g.call_args.kwargs["params"]
    assert params["find"] == "hippocampus"
    assert params["parcellation_id"].endswith("abc-300")


def test_search_regions_missing_parcellation():
    """search_regions errors when parcellation_id is absent."""
    out = _tool("search_regions").run({"find": "hippocampus"})
    assert out["status"] == "error"
    assert "parcellation_id" in out["error"]


def test_get_region_success_encodes_path():
    """get_region URL-encodes the region name into the path."""
    tool = _tool("get_region")
    with patch("tooluniverse.ebrains_atlas_tool.requests.get") as g:
        g.return_value = _mock_response(_REGION)
        out = tool.run(
            {
                "region_id": "CA1 (Hippocampus)",
                "parcellation_id": "minds/core/parcellationatlas/v1.0.0/abc-300",
            }
        )
    assert out["status"] == "success"
    assert out["data"]["name"] == "CA1 (Hippocampus)"
    # region name is URL-encoded into the path (space -> %20, '(' -> %28)
    called_url = g.call_args.args[0]
    assert "/regions/CA1%20%28Hippocampus%29" in called_url


def test_get_region_missing_region_id():
    """get_region errors when region_id is absent."""
    out = _tool("get_region").run(
        {"parcellation_id": "minds/core/parcellationatlas/v1.0.0/abc-300"}
    )
    assert out["status"] == "error"
    assert "region_id" in out["error"]


def test_unknown_operation():
    """An unset/unknown operation returns an error dict."""
    tool = EBRAINSAtlasTool({"name": "x", "type": "EBRAINSAtlasTool", "fields": {}})
    out = tool.run({})
    assert out["status"] == "error"
    assert "operation" in out["error"].lower()


def test_api_error_envelope_becomes_error():
    """A siibra-api error envelope is mapped to a tool error."""
    tool = _tool("search_regions")
    with patch("tooluniverse.ebrains_atlas_tool.requests.get") as g:
        g.return_value = _mock_response(
            {"error": True, "status_code": 404, "message": "Cannot find item"}
        )
        out = tool.run({"parcellation_id": "bad/id"})
    assert out["status"] == "error"
    assert "Cannot find item" in out["error"]


def test_timeout_returns_error():
    """A request timeout returns an error dict, never raises."""
    tool = _tool("list_parcellations")
    with patch("tooluniverse.ebrains_atlas_tool.requests.get") as g:
        g.side_effect = requests.exceptions.Timeout()
        out = tool.run({})
    assert out["status"] == "error"
    assert "Timeout" in out["error"]
