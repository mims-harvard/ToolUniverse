"""eggNOG orthologous-group tool (meta_search + nog_data).

Covers request building, operation routing, success parsing, and error paths
with mocks (no live eggnogapi5.embl.de calls).
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _make_tool(operation):
    from tooluniverse.eggnog_tool import EggNOGTool

    return EggNOGTool(
        {
            "name": f"eggNOG_{operation}",
            "type": "EggNOGTool",
            "fields": {"operation": operation},
        }
    )


def _resp(status_code, json_body=None, raise_value=False):
    r = MagicMock()
    r.status_code = status_code
    if raise_value:
        r.json.side_effect = ValueError("no json")
    else:
        r.json.return_value = json_body
    r.text = "" if json_body is None else "body"
    return r


class TestEggNOGSummary(unittest.TestCase):
    def test_missing_og_id_rejected(self):
        result = _make_tool("get_og_summary").run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("og_id", result["error"])

    @patch("tooluniverse.eggnog_tool.requests.post")
    def test_summary_posts_nognames_and_parses_matches(self, mock_post):
        body = {
            "matches": [
                {
                    "nogname": "COG0001",
                    "funcat": "H",
                    "funcatname": "Coenzyme transport and metabolism",
                    "fundesc": "glutamate-1-semialdehyde 2,1-aminomutase activity",
                    "nseqs": 4869,
                    "nspecies": 3358,
                    "level": 1,
                    "levelname": "root",
                    "quick_members": [["HEML", "1000565", "Methyloversatilis", False]],
                }
            ],
            "search_digest": [1, "0.02", 1.5],
        }
        mock_post.return_value = _resp(200, body)

        result = _make_tool("get_og_summary").run({"og_id": "COG0001"})

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["og_id"], "COG0001")
        self.assertEqual(result["num_levels"], 1)
        self.assertEqual(result["matches"][0]["funcat"], "H")
        # nognames is the field that carries the OG id; others are empty.
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs["json"]["nognames"], "COG0001")
        self.assertIn("User-Agent", kwargs["headers"])

    @patch("tooluniverse.eggnog_tool.requests.post")
    def test_summary_empty_matches_is_error(self, mock_post):
        mock_post.return_value = _resp(200, {"matches": []})
        result = _make_tool("get_og_summary").run({"og_id": "COG0001"})
        self.assertEqual(result["status"], "error")
        self.assertIn("COG0001", result["error"])

    @patch("tooluniverse.eggnog_tool.requests.post")
    def test_summary_http_500_is_error(self, mock_post):
        mock_post.return_value = _resp(500)
        result = _make_tool("get_og_summary").run({"og_id": "NOTREAL"})
        self.assertEqual(result["status"], "error")
        self.assertIn("500", result["error"])


class TestEggNOGAnnotations(unittest.TestCase):
    def test_missing_og_id_rejected(self):
        result = _make_tool("get_og_annotations").run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("og_id", result["error"])

    @patch("tooluniverse.eggnog_tool.requests.get")
    def test_annotations_requests_combined_attrs_and_parses(self, mock_get):
        body = {
            "go_terms": {"Molecular Function": [["GO:0003824", "catalytic activity"]]},
            "go_header": ["ID", "GO term"],
            "kegg_pathways": [["K01845", 1673, "34.4", "94.2"]],
            "kegg_header": ["KO", "SeqCount", "Frequency", "relative_fontsize"],
            "domains": {"PFAM": [["Aminotran_3", 8973, "184", "103"]]},
            "dom_header": ["Domain ID", "SeqCount", "Frequency", "relative_fontsize"],
        }
        mock_get.return_value = _resp(200, body)

        result = _make_tool("get_og_annotations").run({"og_id": "COG0001"})

        self.assertEqual(result["status"], "success")
        self.assertIn("Molecular Function", result["go_terms"])
        self.assertEqual(result["kegg_pathways"][0][0], "K01845")
        self.assertEqual(result["domains"]["PFAM"][0][0], "Aminotran_3")
        url = mock_get.call_args[0][0]
        self.assertIn("go_terms,kegg,domains/COG0001", url)

    @patch("tooluniverse.eggnog_tool.requests.get")
    def test_annotations_http_500_is_error(self, mock_get):
        mock_get.return_value = _resp(500)
        result = _make_tool("get_og_annotations").run({"og_id": "NOTREAL"})
        self.assertEqual(result["status"], "error")
        self.assertIn("500", result["error"])

    @patch("tooluniverse.eggnog_tool.requests.get")
    def test_annotations_non_json_is_error(self, mock_get):
        mock_get.return_value = _resp(200, raise_value=True)
        result = _make_tool("get_og_annotations").run({"og_id": "COG0001"})
        self.assertEqual(result["status"], "error")
        self.assertIn("non-JSON", result["error"])


class TestEggNOGRouting(unittest.TestCase):
    def test_unknown_operation_is_error(self):
        result = _make_tool("bogus").run({"og_id": "COG0001"})
        self.assertEqual(result["status"], "error")
        self.assertIn("Unknown operation", result["error"])


if __name__ == "__main__":
    unittest.main()
