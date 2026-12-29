"""EBRAINS atlas errors must say what the service said, and a requested
coordinate space must not be dropped in silence.

siibra-api answers an unknown region with HTTP 500 and an unknown
parcellation with HTTP 404, both carrying the reason in a nested JSON
message; reporting only "HTTP 500" made a wrong id look like an outage. A
region asked for in a space its parcellation is not mapped in comes back with
HTTP 200 and no coordinates at all. All network access is mocked.
"""

import json
from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.ebrains_atlas_tool import EBRAINSAtlasTool

pytestmark = pytest.mark.unit

_PARCELLATION = "minds/core/parcellationatlas/v1.0.0/abc-300"
_MOUSE_SPACE = "minds/core/referencespace/v1.0.0/265d32a0-3d84-40a5-926f-bf89f68212b9"
_MNI152 = "minds/core/referencespace/v1.0.0/dafcffc5-4826-4bf1-8ff6-46b8a31ff8e2"


def _tool(operation):
    return EBRAINSAtlasTool(
        {
            "name": f"EBRAINS_atlas_{operation}",
            "type": "EBRAINSAtlasTool",
            "fields": {"operation": operation},
        }
    )


def _error_response(status_code, inner):
    """A siibra-api error body: the reason is JSON inside ``message``."""
    resp = MagicMock()
    resp.status_code = status_code
    body = {
        "error": True,
        "status_code": status_code,
        "message": json.dumps(inner),
    }
    resp.json.return_value = body
    resp.text = json.dumps(body)
    error = requests.exceptions.HTTPError(response=resp)
    error.response = resp
    resp.raise_for_status.side_effect = error
    return resp


def test_unknown_region_says_it_could_not_be_decoded():
    tool = _tool("get_region")
    with patch("tooluniverse.ebrains_atlas_tool.requests.get") as g:
        g.return_value = _error_response(
            500,
            {
                "detail": "Some error occurred",
                "error": (
                    "'Nonexistent Region XYZ' could not be decoded under "
                    "'Julich-Brain Cytoarchitectonic Atlas (v3.0.3)'"
                ),
            },
        )
        out = tool.run(
            {"region_id": "Nonexistent Region XYZ", "parcellation_id": _PARCELLATION}
        )

    assert out["status"] == "error"
    assert "could not be decoded" in out["error"]
    assert "Julich-Brain" in out["error"]
    # An unknown id must be distinguishable from an outage.
    assert out["error_type"] == "not_found"


def test_unknown_parcellation_lists_the_ones_that_exist():
    tool = _tool("search_regions")
    with patch("tooluniverse.ebrains_atlas_tool.requests.get") as g:
        g.return_value = _error_response(
            404,
            {
                "detail": "Cannot find item",
                "error": (
                    "InstanceTable has no entry matching the specification "
                    "'not/a/real/parcellation'. Possible values are: "
                    "JULICH_BRAIN_CYTOARCHITECTONIC_ATLAS_V3_0_3, "
                    "ALLEN_MOUSE_COMMON_COORDINATE_FRAMEWORK_V3_2017"
                ),
            },
        )
        out = tool.run({"parcellation_id": "not/a/real/parcellation"})

    assert out["status"] == "error"
    assert "JULICH_BRAIN_CYTOARCHITECTONIC_ATLAS_V3_0_3" in out["error"]
    assert out["error_type"] == "not_found"


def _region_response(best_view_point):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        "@type": "siibra-0.4/region",
        "name": "CA1 (Hippocampus)",
        "hasAnnotation": {
            "displayColor": "#7d09a7",
            "bestViewPoint": best_view_point,
        },
    }
    resp.raise_for_status.return_value = None
    return resp


def test_a_space_the_region_is_not_mapped_in_is_not_a_silent_success():
    """A human region has no location in the Allen Mouse framework."""
    tool = _tool("get_region")
    with patch("tooluniverse.ebrains_atlas_tool.requests.get") as g:
        g.return_value = _region_response(None)
        out = tool.run(
            {
                "region_id": "CA1 (Hippocampus)",
                "parcellation_id": _PARCELLATION,
                "space_id": _MOUSE_SPACE,
            }
        )

    assert out["status"] == "success"
    assert out["metadata"]["space_id_requested"] == _MOUSE_SPACE
    assert out["metadata"]["location_returned"] is False
    assert "no coordinate" in out["metadata"]["note"]


def test_a_coordinate_names_the_space_it_is_in():
    tool = _tool("get_region")
    with patch("tooluniverse.ebrains_atlas_tool.requests.get") as g:
        g.return_value = _region_response(
            {
                "coordinateSpace": {"@id": _MNI152},
                "coordinates": [{"value": 28.99}, {"value": -25.4}, {"value": -12.7}],
            }
        )
        out = tool.run(
            {
                "region_id": "CA1 (Hippocampus)",
                "parcellation_id": _PARCELLATION,
                "space_id": _MNI152,
            }
        )

    assert out["status"] == "success"
    assert out["metadata"]["location_returned"] is True
    assert out["metadata"]["space_id_returned"] == _MNI152
    assert "note" not in out["metadata"]


def test_a_coordinate_in_another_space_is_called_out():
    tool = _tool("get_region")
    with patch("tooluniverse.ebrains_atlas_tool.requests.get") as g:
        g.return_value = _region_response(
            {
                "coordinateSpace": {"@id": _MOUSE_SPACE},
                "coordinates": [{"value": 1.0}, {"value": 2.0}, {"value": 3.0}],
            }
        )
        out = tool.run(
            {
                "region_id": "CA1 (Hippocampus)",
                "parcellation_id": _PARCELLATION,
                "space_id": _MNI152,
            }
        )

    assert out["metadata"]["space_id_returned"] == _MOUSE_SPACE
    assert "not the requested" in out["metadata"]["note"]
