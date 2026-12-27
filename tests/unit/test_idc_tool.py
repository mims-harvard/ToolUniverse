"""NCI Imaging Data Commons (IDC) v3 tool.

Covers operation dispatch, filter translation, pagination body building and
error paths with mocks (no live api.imaging.datacommons.cancer.gov calls).
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _make_tool(operation):
    from tooluniverse.idc_tool import IDCTool

    return IDCTool(
        {
            "name": f"IDC_{operation}",
            "type": "IDCTool",
            "fields": {"operation": operation},
        }
    )


def _resp(status_code, json_body, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_body
    r.text = text
    return r


class TestListCollections(unittest.TestCase):
    def test_list_collections_returns_array_with_count(self):
        tool = _make_tool("list_collections")
        body = [{"collection_id": "tcga_brca"}, {"collection_id": "nlst"}]
        with patch(
            "tooluniverse.idc_tool.requests.request", return_value=_resp(200, body)
        ) as req:
            result = tool.run({})
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["data"], body)
        method, url = req.call_args.args[0], req.call_args.args[1]
        self.assertEqual(method, "GET")
        self.assertTrue(url.endswith("/collections"))

    def test_non_list_payload_is_error(self):
        tool = _make_tool("list_collections")
        with patch(
            "tooluniverse.idc_tool.requests.request",
            return_value=_resp(200, {"unexpected": True}),
        ):
            result = tool.run({})
        self.assertEqual(result["status"], "error")


class TestCohortCounts(unittest.TestCase):
    def test_requires_a_filter(self):
        result = _make_tool("cohort_counts").run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("filter", result["error"].lower())

    def test_builds_terms_from_friendly_args(self):
        tool = _make_tool("cohort_counts")
        with patch(
            "tooluniverse.idc_tool.requests.request",
            return_value=_resp(200, {"patients": 1098, "series": 10463}),
        ) as req:
            result = tool.run({"collection_id": ["tcga_brca"], "modality": ["MR"]})
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["data"]["patients"], 1098)
        sent = req.call_args.kwargs["json"]
        self.assertEqual(
            sent["filters"]["terms"],
            {"collection_id": ["tcga_brca"], "Modality": ["MR"]},
        )

    def test_scalar_filter_value_is_wrapped_in_list(self):
        tool = _make_tool("cohort_counts")
        with patch(
            "tooluniverse.idc_tool.requests.request",
            return_value=_resp(200, {"series": 1}),
        ) as req:
            tool.run({"body_part_examined": "BREAST", "analysis_results": "exclude"})
        sent = req.call_args.kwargs["json"]
        self.assertEqual(sent["filters"]["terms"]["BodyPartExamined"], ["BREAST"])
        self.assertEqual(sent["filters"]["analysis_results"], "exclude")


class TestCohortManifest(unittest.TestCase):
    def test_pagination_defaults_and_overrides(self):
        tool = _make_tool("cohort_manifest")
        with patch(
            "tooluniverse.idc_tool.requests.request",
            return_value=_resp(200, {"total_series": 1858, "series": []}),
        ) as req:
            tool.run({"collection_id": ["tcga_brca"], "page_size": 3})
        sent = req.call_args.kwargs["json"]
        self.assertEqual(sent["page"], 0)
        self.assertEqual(sent["page_size"], 3)
        self.assertTrue(sent["include_rows"])
        self.assertEqual(sent["filters"]["terms"], {"collection_id": ["tcga_brca"]})

    def test_extra_terms_merge(self):
        tool = _make_tool("cohort_manifest")
        with patch(
            "tooluniverse.idc_tool.requests.request",
            return_value=_resp(200, {"series": []}),
        ) as req:
            tool.run({"extra_terms": {"PatientID": ["TCGA-AO-A03M"]}})
        sent = req.call_args.kwargs["json"]
        self.assertEqual(sent["filters"]["terms"], {"PatientID": ["TCGA-AO-A03M"]})


class TestErrorsAndDispatch(unittest.TestCase):
    def test_http_error_becomes_error_dict(self):
        tool = _make_tool("list_collections")
        with patch(
            "tooluniverse.idc_tool.requests.request",
            return_value=_resp(500, None, text="boom"),
        ):
            result = tool.run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("500", result["error"])

    def test_timeout_becomes_error_dict(self):
        import requests

        tool = _make_tool("cohort_counts")
        with patch(
            "tooluniverse.idc_tool.requests.request",
            side_effect=requests.exceptions.Timeout(),
        ):
            result = tool.run({"collection_id": ["tcga_brca"]})
        self.assertEqual(result["status"], "error")
        self.assertIn("timed out", result["error"].lower())

    def test_unknown_operation(self):
        result = _make_tool("nope").run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("Unknown operation", result["error"])


if __name__ == "__main__":
    unittest.main()
