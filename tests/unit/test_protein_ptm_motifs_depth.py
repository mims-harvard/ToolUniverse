"""Protein PTM / motif depth tools: parse + error-path coverage (mocked HTTP).

Covers two new tools that close confirmed capability gaps in the
``protein-ptm-motifs`` cluster:

* ``iPTMnet_get_proteoform_ppi`` (iPTMnetTool, operation ``get_proteoform_ppi``)
  — proteoform-state-level protein-protein interactions keyed on PRO ontology
  proteoform IDs (isoform + modification state), from the iPTMnet
  ``/{ac}/proteoformsppi`` endpoint. Distinct from the residue-level
  ``/ptmppi`` data already exposed by ``iPTMnet_get_ptm_ppi``.

All network calls are mocked; these tests never touch the live APIs.
"""

import unittest
from unittest.mock import patch, MagicMock

import pytest

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# iPTMnet_get_proteoform_ppi
# ---------------------------------------------------------------------------


def _iptmnet_tool():
    from tooluniverse.iptmnet_tool import iPTMnetTool

    return iPTMnetTool(
        {
            "name": "iPTMnet_get_proteoform_ppi",
            "parameter": {"required": ["operation", "uniprot_id"]},
        }
    )


# Real-shaped payload from GET /api/Q15796/proteoformsppi (SMAD2).
_IPTMNET_PROTEOFORM_PPI = [
    {
        "protein_1": {"pro_id": "PR:000025934", "label": "hSMAD2/iso:Long/Phos:1"},
        "relation": "Interaction",
        "protein_2": {"pro_id": "PR:Q13485", "label": "hSMAD4"},
        "source": {"name": "PRO", "label": "pro"},
        "pmids": ["9311995"],
    },
    {
        "protein_1": {"pro_id": "PR:000045371", "label": "hSMAD2/iso:Long/UnPhos:1"},
        "relation": "Interaction",
        "protein_2": {},
        "source": {"name": "PRO"},
        "pmids": ["8980228"],
    },
]


class TestIPTMnetProteoformPPI(unittest.TestCase):
    def test_parses_proteoform_keyed_interactions(self):
        """PRO ontology proteoform IDs + labels are surfaced for both interactants."""
        tool = _iptmnet_tool()
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = _IPTMNET_PROTEOFORM_PPI
        with patch.object(tool.session, "get", return_value=resp) as get:
            result = tool.run(
                {"operation": "get_proteoform_ppi", "uniprot_id": "Q15796"}
            )

        # Hit the proteoformsppi endpoint, not ptmppi.
        called_url = get.call_args[0][0]
        self.assertTrue(called_url.endswith("/Q15796/proteoformsppi"))

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["metadata"]["total_interactions"], 2)

        first = result["data"][0]
        self.assertEqual(first["protein_1_pro_id"], "PR:000025934")
        self.assertEqual(first["protein_1_label"], "hSMAD2/iso:Long/Phos:1")
        self.assertEqual(first["relation"], "Interaction")
        self.assertEqual(first["protein_2_pro_id"], "PR:Q13485")
        self.assertEqual(first["protein_2_label"], "hSMAD4")
        self.assertEqual(first["source"], "PRO")
        self.assertEqual(first["pmids"], ["9311995"])

        # Missing protein_2 must not raise; empty strings instead.
        second = result["data"][1]
        self.assertEqual(second["protein_2_pro_id"], "")
        self.assertEqual(second["protein_2_label"], "")

    def test_operation_inferred_from_tool_name(self):
        """Tool name alone selects get_proteoform_ppi (not get_proteoforms)."""
        tool = _iptmnet_tool()
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = _IPTMNET_PROTEOFORM_PPI
        with patch.object(tool.session, "get", return_value=resp) as get:
            result = tool.run({"uniprot_id": "Q15796"})
        self.assertEqual(result["status"], "success")
        self.assertTrue(get.call_args[0][0].endswith("/Q15796/proteoformsppi"))

    def test_missing_uniprot_id_errors(self):
        """No uniprot_id -> structured error, no network call, no raise."""
        tool = _iptmnet_tool()
        with patch.object(tool.session, "get") as get:
            result = tool.run({"operation": "get_proteoform_ppi"})
        self.assertEqual(result["status"], "error")
        self.assertIn("uniprot_id", result["error"])
        get.assert_not_called()

    def test_not_found_returns_error(self):
        """404 from iPTMnet -> structured error envelope, never raises."""
        tool = _iptmnet_tool()
        resp = MagicMock()
        resp.status_code = 404
        with patch.object(tool.session, "get", return_value=resp):
            result = tool.run(
                {"operation": "get_proteoform_ppi", "uniprot_id": "NOPE99"}
            )
        self.assertEqual(result["status"], "error")
        self.assertIn("NOPE99", result["error"])

    def test_network_error_is_caught(self):
        """A raised requests exception is swallowed into an error envelope."""
        import requests

        tool = _iptmnet_tool()
        with patch.object(
            tool.session, "get", side_effect=requests.exceptions.ConnectionError()
        ):
            result = tool.run(
                {"operation": "get_proteoform_ppi", "uniprot_id": "Q15796"}
            )
        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
