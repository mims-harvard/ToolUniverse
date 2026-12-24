"""Disbiome and BugSigDB microbe-disease association tools.

Covers the success envelopes, client-side filtering, and error paths
(missing operation, no filter, HTTP/timeout) with mocks -- no live calls.
"""

import tempfile
import unittest
from unittest.mock import MagicMock, patch

import requests
import pytest

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------- #
# Canned responses
# --------------------------------------------------------------------------- #
DISBIOME_EXPERIMENTS = [
    {
        "experiment_id": 1,
        "qualitative_outcome": "Elevated",
        "disease_name": "Autism",
        "organism_name": "Lactobacillus",
        "organism_ncbi_id": 1591,
        "sample_name": "Faeces",
    },
    {
        "experiment_id": 2,
        "qualitative_outcome": "Reduced",
        "disease_name": "Obesity",
        "organism_name": "Bacteroides",
        "organism_ncbi_id": 816,
        "sample_name": "Faeces",
    },
]
DISBIOME_DISEASES = [
    {"disease_id": 1, "name": "Autism", "meddra_id": 10080683},
    {"disease_id": 2, "name": "Obesity", "meddra_id": 10029883},
]
DISBIOME_ORGANISMS = [
    {"organism_id": 1, "name": "Lactobacillus", "ncbi_id": 1591},
    {"organism_id": 2, "name": "Bacteroides", "ncbi_id": 816},
]

BUGSIGDB_CSV = (
    "# BugSigDB 2026-01-01, License: CC-BY, URL: https://bugsigdb.org\n"
    "BSDB ID,Condition,Body site,Abundance in Group 1,MetaPhlAn taxon names,"
    "NCBI Taxonomy IDs,PMID,Year\n"
    "bsdb:1/1/1,Colorectal cancer,Feces,increased,g__Fusobacterium,848,12345,2012\n"
    "bsdb:2/1/1,Colorectal cancer,Feces,decreased,g__Roseburia,841,12345,2012\n"
    "bsdb:3/1/1,Obesity,Feces,increased,g__Prevotella,838,67890,2015\n"
)


def _json_resp(body):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = body
    r.raise_for_status.return_value = None
    return r


def _file_resp(text):
    r = MagicMock()
    r.__enter__.return_value = r
    r.iter_content.return_value = [text.encode()]
    return r


def _disbiome_tool():
    from tooluniverse.disbiome_tool import DisbiomeTool

    return DisbiomeTool({"name": "Disbiome_x", "type": "DisbiomeTool"})


def _bugsigdb_tool():
    from tooluniverse.bugsigdb_tool import BugSigDBTool

    return BugSigDBTool({"name": "BugSigDB_x", "type": "BugSigDBTool"})


def _clear_caches():
    import tooluniverse.disbiome_tool as dz

    dz._CACHE.clear()


class TestDisbiomeTool(unittest.TestCase):
    def setUp(self):
        _clear_caches()

    def _get_router(self, endpoint_map):
        def router(url, *args, **kwargs):
            for key, body in endpoint_map.items():
                if url.endswith(key):
                    return _json_resp(body)
            raise AssertionError(f"unexpected url {url}")

        return router

    def test_missing_operation(self):
        """A missing operation argument returns an error, not a raise."""
        result = _disbiome_tool().run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("operation", result["error"])

    def test_search_requires_a_filter(self):
        """Searching with no filter returns an actionable error."""
        result = _disbiome_tool().run({"operation": "search_experiments"})
        self.assertEqual(result["status"], "error")

    def test_search_filters_by_disease_and_organism(self):
        """Disease and organism filters intersect, case-insensitively."""
        with patch("tooluniverse.disbiome_tool.requests.get") as get:
            get.side_effect = self._get_router({"/experiment": DISBIOME_EXPERIMENTS})
            result = _disbiome_tool().run(
                {
                    "operation": "search_experiments",
                    "disease": "autism",
                    "organism": "Lactobacillus",
                }
            )
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(result["data"]), 1)
        self.assertEqual(result["data"][0]["disease_name"], "Autism")
        self.assertEqual(result["data"][0]["qualitative_outcome"], "Elevated")
        self.assertEqual(result["metadata"]["total_matches"], 1)

    def test_list_diseases_with_search(self):
        """list_diseases filters by substring on the disease name."""
        with patch("tooluniverse.disbiome_tool.requests.get") as get:
            get.side_effect = self._get_router({"/disease": DISBIOME_DISEASES})
            result = _disbiome_tool().run(
                {"operation": "list_diseases", "search": "obes"}
            )
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(result["data"]), 1)
        self.assertEqual(result["data"][0]["name"], "Obesity")

    def test_list_organisms(self):
        """list_organisms returns the full organism collection."""
        with patch("tooluniverse.disbiome_tool.requests.get") as get:
            get.side_effect = self._get_router({"/organism": DISBIOME_ORGANISMS})
            result = _disbiome_tool().run({"operation": "list_organisms"})
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(result["data"]), 2)

    def test_timeout_is_an_error_not_an_exception(self):
        """A request timeout becomes an error dict."""
        with patch("tooluniverse.disbiome_tool.requests.get") as get:
            get.side_effect = requests.exceptions.Timeout()
            result = _disbiome_tool().run(
                {"operation": "search_experiments", "disease": "Autism"}
            )
        self.assertEqual(result["status"], "error")
        self.assertIn("timed out", result["error"])


class TestBugSigDBTool(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        cache = patch(
            "tooluniverse.cached_download.get_user_cache_dir",
            return_value=folder.name,
        )
        cache.start()
        self.addCleanup(cache.stop)

    def test_missing_operation(self):
        """A missing operation argument returns an error, not a raise."""
        result = _bugsigdb_tool().run({})
        self.assertEqual(result["status"], "error")

    def test_search_requires_a_filter(self):
        """Searching with no filter returns an actionable error."""
        result = _bugsigdb_tool().run({"operation": "search_signatures"})
        self.assertEqual(result["status"], "error")

    def test_search_filters_and_parses_taxa(self):
        """Condition and body-site filters match and taxa are parsed into a list."""
        with patch("tooluniverse.cached_download.requests.get") as get:
            get.return_value = _file_resp(BUGSIGDB_CSV)
            result = _bugsigdb_tool().run(
                {
                    "operation": "search_signatures",
                    "condition": "colorectal cancer",
                    "body_site": "Feces",
                }
            )
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["metadata"]["total_matches"], 2)
        first = result["data"][0]
        self.assertEqual(first["Condition"], "Colorectal cancer")
        self.assertEqual(first["Abundance in Group 1"], "increased")
        self.assertEqual(first["taxa"], ["g__Fusobacterium"])

    def test_search_by_taxon(self):
        """The taxon filter matches against the signature's member taxa."""
        with patch("tooluniverse.cached_download.requests.get") as get:
            get.return_value = _file_resp(BUGSIGDB_CSV)
            result = _bugsigdb_tool().run(
                {"operation": "search_signatures", "taxon": "Prevotella"}
            )
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(result["data"]), 1)
        self.assertEqual(result["data"][0]["Condition"], "Obesity")

    def test_list_conditions_counts_and_sorts(self):
        """list_conditions counts signatures per condition, sorted by count."""
        with patch("tooluniverse.cached_download.requests.get") as get:
            get.return_value = _file_resp(BUGSIGDB_CSV)
            result = _bugsigdb_tool().run({"operation": "list_conditions"})
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["data"][0]["condition"], "Colorectal cancer")
        self.assertEqual(result["data"][0]["signature_count"], 2)

    def test_http_error_is_an_error_dict(self):
        """An HTTP error becomes an error dict, not a raise."""
        resp = MagicMock()
        resp.status_code = 500
        err = requests.exceptions.HTTPError()
        err.response = resp
        with patch("tooluniverse.cached_download.requests.get") as get:
            get.return_value = _file_resp("")
            get.return_value.raise_for_status.side_effect = err
            result = _bugsigdb_tool().run(
                {"operation": "search_signatures", "condition": "Obesity"}
            )
        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
