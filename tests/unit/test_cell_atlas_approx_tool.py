"""Cell Atlas Approximations tool (cross-species single-cell reference atlases).

Covers operation resolution, parameter construction, the organ/celltype
mutual-exclusion rule, pass-through of the upstream JSON, and error paths.
All HTTP is mocked; no live api.atlasapprox.org calls are made.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _make_tool(operation):
    from tooluniverse.cell_atlas_approx_tool import CellAtlasApproxTool

    return CellAtlasApproxTool(
        {
            "name": f"CellAtlasApprox_{operation}",
            "type": "CellAtlasApproxTool",
            "fields": {"operation": operation},
        }
    )


def _resp(status_code, json_body):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_body
    return r


class TestOperationResolution(unittest.TestCase):
    def test_operation_injected_from_fields(self):
        """Operation resolves from fields when absent in arguments."""
        tool = _make_tool("list_organisms")
        with patch.object(
            tool.session, "get", return_value=_resp(200, {"organisms": ["h_sapiens"]})
        ) as mocked:
            # no "operation" key in arguments -> resolved from fields
            result = tool.run({})
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["data"], {"organisms": ["h_sapiens"]})
        called_url = mocked.call_args[0][0]
        self.assertTrue(called_url.endswith("/organisms"))

    def test_unknown_operation(self):
        """Unknown operation returns an error envelope."""
        result = _make_tool("list_organisms").run({"operation": "bogus"})
        self.assertEqual(result["status"], "error")
        self.assertIn("bogus", result["error"])


class TestParameterConstruction(unittest.TestCase):
    def test_list_organs_requires_organism(self):
        """list_organs requires the organism parameter."""
        result = _make_tool("list_organs").run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("organism", result["error"])

    def test_average_passes_features_and_organ(self):
        """average_expression forwards organism/organ/features and omits celltype."""
        tool = _make_tool("average_expression")
        body = {"features": ["INS"], "average": [[1.0]], "celltypes": ["beta"]}
        with patch.object(tool.session, "get", return_value=_resp(200, body)) as mocked:
            result = tool.run(
                {"organism": "h_sapiens", "organ": "pancreas", "features": "INS,GCG"}
            )
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["data"], body)
        params = mocked.call_args.kwargs["params"]
        self.assertEqual(params["organism"], "h_sapiens")
        self.assertEqual(params["organ"], "pancreas")
        self.assertEqual(params["features"], "INS,GCG")
        self.assertNotIn("celltype", params)

    def test_features_list_is_joined(self):
        """A list of features is joined into a comma-separated string."""
        tool = _make_tool("average_expression")
        with patch.object(tool.session, "get", return_value=_resp(200, {})) as mocked:
            tool.run(
                {
                    "organism": "h_sapiens",
                    "celltype": "beta",
                    "features": ["INS", "GCG"],
                }
            )
        params = mocked.call_args.kwargs["params"]
        self.assertEqual(params["features"], "INS,GCG")
        self.assertEqual(params["celltype"], "beta")
        self.assertNotIn("organ", params)

    def test_marker_default_number(self):
        """marker_genes defaults number to 10."""
        tool = _make_tool("marker_genes")
        with patch.object(tool.session, "get", return_value=_resp(200, {})) as mocked:
            tool.run(
                {"organism": "h_sapiens", "organ": "lung", "celltype": "fibroblast"}
            )
        self.assertEqual(mocked.call_args.kwargs["params"]["number"], 10)


class TestMutualExclusion(unittest.TestCase):
    def test_both_organ_and_celltype_rejected(self):
        """Supplying both organ and celltype is rejected."""
        result = _make_tool("average_expression").run(
            {
                "organism": "h_sapiens",
                "organ": "lung",
                "celltype": "T",
                "features": "PTPRC",
            }
        )
        self.assertEqual(result["status"], "error")
        self.assertIn("exactly one", result["error"])

    def test_neither_organ_nor_celltype_rejected(self):
        """Supplying neither organ nor celltype is rejected."""
        result = _make_tool("fraction_detected").run(
            {"organism": "h_sapiens", "features": "PTPRC"}
        )
        self.assertEqual(result["status"], "error")
        self.assertIn("exactly one", result["error"])


class TestErrorPaths(unittest.TestCase):
    def test_http_error_message_surfaced(self):
        """The upstream HTTP error message is surfaced in the envelope."""
        tool = _make_tool("list_organs")
        body = {"message": "Organism not found: n_otreal.", "error": {}}
        with patch.object(tool.session, "get", return_value=_resp(400, body)):
            result = tool.run({"organism": "n_otreal"})
        self.assertEqual(result["status"], "error")
        self.assertIn("Organism not found", result["error"])

    def test_timeout_returns_error(self):
        """A request timeout returns an error envelope."""
        import requests

        tool = _make_tool("list_organisms")
        with patch.object(
            tool.session, "get", side_effect=requests.exceptions.Timeout()
        ):
            result = tool.run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("timed out", result["error"])


if __name__ == "__main__":
    unittest.main()
