"""Cell Model Passports tool (donor/tumour clinical annotation + data files).

Covers name resolution, JSON:API relationship resolution, record completeness
and error paths with mocks (no live cellmodelpassports.sanger.ac.uk calls).
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _make_tool(operation):
    from tooluniverse.cell_model_passports_tool import CellModelPassportsTool

    return CellModelPassportsTool(
        {
            "name": f"CellModelPassports_{operation}",
            "type": "CellModelPassportsTool",
            "fields": {"operation": operation},
        }
    )


def _resp(status_code, json_body):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_body
    r.raise_for_status.return_value = None
    r.text = ""
    return r


class TestInputValidation(unittest.TestCase):
    def test_missing_identifier_rejected(self):
        result = _make_tool("get_sample_annotation").run({})
        self.assertEqual(result["status"], "error")
        self.assertIn("model_id", result["error"])

    def test_unknown_operation(self):
        result = _make_tool("get_sample_annotation").run({"operation": "bogus"})
        self.assertEqual(result["status"], "error")
        self.assertIn("bogus", result["error"])


class TestSampleAnnotation(unittest.TestCase):
    def test_full_records_and_relationships_resolved(self):
        tool = _make_tool("get_sample_annotation")
        body = {
            "data": {
                "id": "SIDM00192",
                "attributes": {"names": ["SNU-1033"], "model_type": "Cell Line"},
                "relationships": {
                    "sample": {"data": {"type": "sample", "id": "SIDS00612"}}
                },
            },
            "included": [
                {
                    "type": "sample",
                    "id": "SIDS00612",
                    "attributes": {
                        "tissue_status": "Tumour",
                        "sample_site": "Rectum",
                        "tnm_t": None,
                    },
                    "relationships": {
                        "tissue": {"data": {"type": "tissue", "id": 2}},
                        "cancer_type": {"data": {"type": "cancer_type", "id": 2}},
                        "patient": {"data": {"type": "patient", "id": "SIDP00541"}},
                    },
                },
                {"type": "tissue", "id": 2, "attributes": {"name": "Large Intestine"}},
                {
                    "type": "cancer_type",
                    "id": 2,
                    "attributes": {"name": "Colorectal Carcinoma"},
                },
                {
                    "type": "patient",
                    "id": "SIDP00541",
                    "attributes": {"gender": "Female", "ethnicity": "East Asian"},
                },
            ],
        }
        with patch("tooluniverse.cell_model_passports_tool.requests.get") as get:
            get.return_value = _resp(200, body)
            result = tool.run({"model_id": "SIDM00192"})

        self.assertEqual(result["status"], "success")
        data = result["data"]
        self.assertEqual(data["tissue"], "Large Intestine")
        self.assertEqual(data["cancer_type"], "Colorectal Carcinoma")
        self.assertEqual(data["patient_id"], "SIDP00541")
        # Complete clinical records are returned, not a hand-picked subset.
        self.assertIn("tnm_t", data["sample"])
        self.assertEqual(data["sample"]["sample_site"], "Rectum")
        self.assertEqual(data["patient"]["ethnicity"], "East Asian")
        # model_id (not model_name) means no name-search round-trip.
        self.assertTrue(get.call_args.args[0].endswith("/models/SIDM00192"))

    def test_name_resolution_prefers_exact_match(self):
        tool = _make_tool("get_sample_annotation")
        search_body = {
            "data": [
                {"id": "SIDM01209", "attributes": {"names": ["HeLaSF"]}},
                {"id": "SIDM00846", "attributes": {"names": ["HeLa", "other"]}},
            ]
        }
        model_body = {
            "data": {
                "id": "SIDM00846",
                "attributes": {"names": ["HeLa"]},
                "relationships": {},
            },
            "included": [],
        }
        with patch("tooluniverse.cell_model_passports_tool.requests.get") as get:
            get.side_effect = [_resp(200, search_body), _resp(200, model_body)]
            result = tool.run({"model_name": "HeLa"})

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["data"]["model_id"], "SIDM00846")
        # First call hits the name-search endpoint with the q param.
        self.assertIn("/search/models", get.call_args_list[0].args[0])
        self.assertEqual(get.call_args_list[0].kwargs["params"]["q"], "HeLa")

    def test_unresolved_name_returns_message_not_error(self):
        tool = _make_tool("get_sample_annotation")
        with patch("tooluniverse.cell_model_passports_tool.requests.get") as get:
            get.return_value = _resp(200, {"data": []})
            result = tool.run({"model_name": "NoSuchLine"})
        self.assertEqual(result["status"], "success")
        self.assertIsNone(result["data"])
        self.assertIn("NoSuchLine", result["message"])


class TestModelDatafiles(unittest.TestCase):
    def test_file_inventory_flattened(self):
        tool = _make_tool("get_model_datafiles")
        body = {
            "data": [
                {
                    "id": "42752",
                    "attributes": {
                        "url": "https://ega-archive.org/studies/EGAS00001000978",
                        "category": "dataset",
                        "size": None,
                        "meta": {
                            "data_type": "Whole Exome Sequencing",
                            "data_type_abbr": "WES",
                            "filetype": "BAM/CRAM",
                            "data_source": "Sanger",
                            "dataset_id": "EGAS00001000978",
                        },
                    },
                }
            ]
        }
        with patch("tooluniverse.cell_model_passports_tool.requests.get") as get:
            get.return_value = _resp(200, body)
            result = tool.run({"model_id": "SIDM00001"})

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["data"]["count"], 1)
        f = result["data"]["files"][0]
        self.assertEqual(f["data_type"], "Whole Exome Sequencing")
        self.assertEqual(f["filetype"], "BAM/CRAM")
        self.assertEqual(f["url"], "https://ega-archive.org/studies/EGAS00001000978")
        self.assertTrue(get.call_args.args[0].endswith("/models/SIDM00001/files"))

    def test_404_returns_message(self):
        tool = _make_tool("get_model_datafiles")
        with patch("tooluniverse.cell_model_passports_tool.requests.get") as get:
            get.return_value = _resp(404, {})
            result = tool.run({"model_id": "SIDM99999"})
        self.assertEqual(result["status"], "success")
        self.assertIsNone(result["data"])

    def test_timeout_returns_error_dict(self):
        import requests

        tool = _make_tool("get_model_datafiles")
        with patch("tooluniverse.cell_model_passports_tool.requests.get") as get:
            get.side_effect = requests.exceptions.Timeout()
            result = tool.run({"model_id": "SIDM00001"})
        self.assertEqual(result["status"], "error")
        self.assertIn("timeout", result["error"].lower())


if __name__ == "__main__":
    unittest.main()
