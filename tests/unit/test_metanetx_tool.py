"""MetaNetX / MNXref id-mapper tool.

Covers request building, operation injection, the found/not-found split, and
error paths with mocks (no live metanetx.org calls).
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

import requests

pytestmark = pytest.mark.unit


def _make_tool(operation):
    from tooluniverse.metanetx_tool import MetaNetXTool

    return MetaNetXTool(
        {
            "name": f"MetaNetX_{operation}",
            "type": "MetaNetXTool",
            "fields": {"operation": operation},
        }
    )


def _resp(json_body):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = json_body
    r.raise_for_status.return_value = None
    return r


class TestMetaNetXMetabolite(unittest.TestCase):
    def test_missing_query_rejected(self):
        result = _make_tool("map_metabolite").run({"operation": "map_metabolite"})
        self.assertEqual(result["status"], "error")
        self.assertIn("query", result["error"])

    def test_maps_foreign_id_and_forwards_chem_index(self):
        tool = _make_tool("map_metabolite")
        body = {
            "kegg.compound:C00031": {
                "mnx_id": "MNXM1364061",
                "name": "D-glucose",
                "xrefs": ["chebi:4167", "bigg.metabolite:glc__D"],
            }
        }
        with patch("tooluniverse.metanetx_tool.request_with_retry") as req:
            req.return_value = _resp(body)
            result = tool.run(
                {"operation": "map_metabolite", "query": "kegg.compound:C00031"}
            )

        self.assertEqual(result["status"], "success")
        self.assertTrue(result["found"])
        self.assertEqual(result["query"], "kegg.compound:C00031")
        self.assertEqual(result["data"]["mnx_id"], "MNXM1364061")
        # chem index is forwarded, query stripped
        params = req.call_args.kwargs["params"]
        self.assertEqual(params["query_index"], "chem")
        self.assertEqual(params["query_list"], "kegg.compound:C00031")
        self.assertEqual(params["output_format"], "JSON")

    def test_unknown_id_is_success_found_false(self):
        tool = _make_tool("map_metabolite")
        with patch("tooluniverse.metanetx_tool.request_with_retry") as req:
            req.return_value = _resp({"NOTAREALID999": {}})
            result = tool.run({"operation": "map_metabolite", "query": "NOTAREALID999"})
        self.assertEqual(result["status"], "success")
        self.assertFalse(result["found"])
        self.assertEqual(result["data"], {})


class TestMetaNetXReactionAndCompartment(unittest.TestCase):
    def test_reaction_uses_reac_index(self):
        tool = _make_tool("map_reaction")
        body = {"rhea:15969": {"mnx_id": "MNXR149308", "name": "A = B"}}
        with patch("tooluniverse.metanetx_tool.request_with_retry") as req:
            req.return_value = _resp(body)
            result = tool.run({"operation": "map_reaction", "query": "rhea:15969"})
        self.assertEqual(result["data"]["mnx_id"], "MNXR149308")
        self.assertEqual(req.call_args.kwargs["params"]["query_index"], "reac")

    def test_compartment_uses_comp_index(self):
        tool = _make_tool("map_compartment")
        body = {"bigg.compartment:c": {"mnx_id": "MNXC3", "name": "cytoplasm"}}
        with patch("tooluniverse.metanetx_tool.request_with_retry") as req:
            req.return_value = _resp(body)
            result = tool.run(
                {"operation": "map_compartment", "query": "bigg.compartment:c"}
            )
        self.assertEqual(result["data"]["mnx_id"], "MNXC3")
        self.assertEqual(req.call_args.kwargs["params"]["query_index"], "comp")


class TestMetaNetXErrors(unittest.TestCase):
    def test_unknown_operation_rejected(self):
        result = _make_tool("map_metabolite").run(
            {"operation": "bogus", "query": "MNXM3"}
        )
        self.assertEqual(result["status"], "error")
        self.assertIn("operation", result["error"])

    def test_timeout_returns_error_dict(self):
        tool = _make_tool("map_metabolite")
        with patch("tooluniverse.metanetx_tool.request_with_retry") as req:
            req.side_effect = requests.exceptions.Timeout()
            result = tool.run({"operation": "map_metabolite", "query": "MNXM3"})
        self.assertEqual(result["status"], "error")
        self.assertIn("timed out", result["error"])

    def test_non_json_returns_error_dict(self):
        tool = _make_tool("map_metabolite")
        bad = MagicMock()
        bad.raise_for_status.return_value = None
        bad.json.side_effect = ValueError("no json")
        with patch("tooluniverse.metanetx_tool.request_with_retry") as req:
            req.return_value = bad
            result = tool.run({"operation": "map_metabolite", "query": "MNXM3"})
        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
