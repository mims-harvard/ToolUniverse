"""COCONUT natural-product tools (search + get_compound).

Covers request building, search_type -> API type mapping, id resolution, and
error paths with mocks (no live coconut.naturalproducts.net calls).
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

_CAFFEINE = {
    "identifier": "CNP0228556.0",
    "canonical_smiles": "CN1C(=O)C2=C(N=CN2C)N(C)C1=O",
    "annotation_level": 5,
    "name": "caffeine",
    "iupac_name": "1,3,7-trimethylpurine-2,6-dione",
    "organism_count": 135,
    "citation_count": 13,
    "geo_count": 3,
    "collection_count": 31,
    "active": True,
}


def _search_tool():
    from tooluniverse.coconut_tool import COCONUTSearchTool

    return COCONUTSearchTool(
        {
            "name": "COCONUT_search_compounds",
            "type": "COCONUTSearchTool",
            "fields": {"timeout": 30},
        }
    )


def _compound_tool():
    from tooluniverse.coconut_tool import COCONUTCompoundTool

    return COCONUTCompoundTool(
        {
            "name": "COCONUT_get_compound",
            "type": "COCONUTCompoundTool",
            "fields": {"timeout": 30},
        }
    )


def _resp(status_code, json_body):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_body
    r.raise_for_status.side_effect = None
    return r


def _page(items, total=None, last_page=1, current_page=1):
    return {
        "data": {
            "data": items,
            "total": total if total is not None else len(items),
            "current_page": current_page,
            "last_page": last_page,
            "per_page": len(items) or 24,
        }
    }


class TestSearch(unittest.TestCase):
    def test_missing_query_rejected(self):
        result = _search_tool().run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("query", result["error"])

    def test_bad_search_type_rejected(self):
        result = _search_tool().run({"query": "x", "search_type": "formula"})
        self.assertEqual(result["status"], "error")

    def test_name_maps_to_text_type_and_summarizes(self):
        tool = _search_tool()
        with patch("tooluniverse.coconut_tool.requests.post") as post:
            post.return_value = _resp(200, _page([_CAFFEINE], total=135, last_page=14))
            result = tool.run({"query": "caffeine", "search_type": "name", "limit": 1})

        self.assertEqual(result["status"], "success")
        # name search uses the API's "text" type
        self.assertEqual(post.call_args.kwargs["json"]["type"], "text")
        row = result["data"][0]
        self.assertEqual(row["coconut_id"], "CNP0228556.0")
        self.assertEqual(row["canonical_smiles"], _CAFFEINE["canonical_smiles"])
        self.assertEqual(row["organism_count"], 135)
        # losslessness: full upstream row is carried
        self.assertEqual(row["source_record"], _CAFFEINE)
        self.assertEqual(result["metadata"]["total_results"], 135)
        self.assertTrue(result["metadata"]["has_more"])

    def test_smiles_omits_type(self):
        tool = _search_tool()
        with patch("tooluniverse.coconut_tool.requests.post") as post:
            post.return_value = _resp(200, _page([_CAFFEINE]))
            tool.run({"query": "CN1C=NC2=C1C(=O)N(C(=O)N2C)C", "search_type": "smiles"})
        self.assertNotIn("type", post.call_args.kwargs["json"])

    def test_inchikey_maps_to_inchikey_type(self):
        tool = _search_tool()
        with patch("tooluniverse.coconut_tool.requests.post") as post:
            post.return_value = _resp(200, _page([_CAFFEINE]))
            tool.run(
                {"query": "RYYVLZVUVIJVGH-UHFFFAOYSA-N", "search_type": "inchikey"}
            )
        self.assertEqual(post.call_args.kwargs["json"]["type"], "inchikey")

    def test_bad_limit_rejected(self):
        self.assertEqual(
            _search_tool().run({"query": "x", "limit": 0})["status"], "error"
        )
        self.assertEqual(
            _search_tool().run({"query": "x", "limit": 101})["status"], "error"
        )

    def test_invalid_smiles_500_is_clear_error(self):
        tool = _search_tool()
        with patch("tooluniverse.coconut_tool.requests.post") as post:
            post.return_value = _resp(500, {"message": "could not create molecule"})
            result = tool.run({"query": "notasmiles", "search_type": "smiles"})
        self.assertEqual(result["status"], "error")
        self.assertIn("SMILES", result["error"])

    def test_timeout_is_handled(self):
        import requests

        tool = _search_tool()
        with patch("tooluniverse.coconut_tool.requests.post") as post:
            post.side_effect = requests.exceptions.Timeout()
            result = tool.run({"query": "caffeine"})
        self.assertEqual(result["status"], "error")
        self.assertIn("timed out", result["error"])


class TestGetCompound(unittest.TestCase):
    def test_missing_id_rejected(self):
        result = _compound_tool().run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("coconut_id", result["error"])

    def test_bad_id_format_rejected(self):
        result = _compound_tool().run({"coconut_id": "quercetin"})
        self.assertEqual(result["status"], "error")

    def test_id_without_version_resolves(self):
        tool = _compound_tool()
        with patch("tooluniverse.coconut_tool.requests.post") as post:
            post.return_value = _resp(200, _page([_CAFFEINE]))
            result = tool.run({"coconut_id": "CNP0228556"})

        self.assertEqual(result["status"], "success")
        self.assertEqual(post.call_args.kwargs["json"]["type"], "text")
        self.assertEqual(result["data"]["coconut_id"], "CNP0228556.0")
        self.assertEqual(result["data"]["source_record"], _CAFFEINE)
        self.assertEqual(result["metadata"]["resolved_identifier"], "CNP0228556.0")

    def test_not_found_is_clear_error(self):
        tool = _compound_tool()
        with patch("tooluniverse.coconut_tool.requests.post") as post:
            post.return_value = _resp(200, _page([]))
            result = tool.run({"coconut_id": "CNP9999999"})
        self.assertEqual(result["status"], "error")
        self.assertIn("not found", result["error"])

    def test_unknown_parameter_rejected(self):
        result = _compound_tool().run({"coconut_id": "CNP0228556", "extra": 1})
        self.assertEqual(result["status"], "error")
        self.assertIn("Unknown", result["error"])


if __name__ == "__main__":
    unittest.main()
