"""A down service was reported as a label with nothing in it.

Both families answer HTTP 200 with a web page when the service is unavailable,
and both then read that page as data:

* DailyMed. The five SPL parsers look for LOINC section codes in the body. An
  HTML page has none, so they answered
  ``{"status": "success", "data": {"adverse_reactions": [], "note": "No adverse
  reactions section found"}}`` -- a service outage worded as a label with no
  adverse reactions, no contraindications, no dosing, no interactions and no
  clinical pharmacology. ``DailyMed_get_spl_by_setid`` handed the page itself
  back as ``data.xml``.
* OpenCRAVAT. run.opencravat.org answers every request with HTTP 302 to the
  Karchin lab's "OpenCRAVAT is down for server maintenance" page (measured
  2026-12-24: ``302 -> karchinlab-down.s3-website-us-east-1.amazonaws.com``).
  `requests` follows it, the HTML arrives as HTTP 200, and ``resp.json()``
  raised, so all four tools reported "OpenCRAVAT API error: Expecting value:
  line 1 column 1 (char 0)" -- a JSON complaint for a service that is down.

Fully offline: `requests.get` is patched.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.dailymed_tool import DailyMedSPLParserTool, GetSPLBySetIDTool
from tooluniverse.opencravat_tool import OpenCRAVATTool

pytestmark = pytest.mark.unit

_MAINTENANCE_PAGE = (
    "<!DOCTYPE html>\n<html><head><title>Down for maintenance</title></head>"
    "<body><h1>Down for maintenance</h1></body></html>"
)

_SETID = "030d9bca-a934-6ef9-0000-000000000000"


def _page(text, content_type="text/html", url="https://example.invalid/down"):
    response = MagicMock()
    response.status_code = 200
    response.text = text
    response.url = url
    response.headers = {"content-type": content_type}
    response.raise_for_status.return_value = None
    response.json.side_effect = ValueError("Expecting value: line 1 column 1 (char 0)")
    return response


class TestDailyMed:
    def _parser(self, name, operation):
        self._operation = operation
        return DailyMedSPLParserTool(
            {"name": name, "type": "DailyMedSPLParserTool", "fields": {}}
        )

    def _run(self, tool, response):
        with patch("tooluniverse.dailymed_tool.requests.get", return_value=response):
            return tool.run({"setid": _SETID, "operation": self._operation})

    @pytest.mark.parametrize(
        "name,operation",
        [
            ("DailyMed_parse_adverse_reactions", "parse_adverse_reactions"),
            ("DailyMed_parse_contraindications", "parse_contraindications"),
            ("DailyMed_parse_dosing", "parse_dosing"),
            ("DailyMed_parse_drug_interactions", "parse_drug_interactions"),
            ("DailyMed_parse_clinical_pharmacology", "parse_clinical_pharmacology"),
        ],
    )
    def test_a_web_page_is_not_a_label_without_that_section(self, name, operation):
        tool = self._parser(name, operation)
        result = self._run(tool, _page(_MAINTENANCE_PAGE))
        assert result["status"] == "error"
        assert "web page" in result["error"]
        assert _SETID in result["error"]
        assert "section found" not in result.get("error", "")

    def test_the_page_is_not_handed_back_as_the_label(self):
        tool = GetSPLBySetIDTool(
            {
                "name": "DailyMed_get_spl_by_setid",
                "type": "GetSPLBySetIDTool",
                "fields": {
                    "endpoint_template": (
                        "https://dailymed.nlm.nih.gov/dailymed/services/v2/spls/"
                        "{setid}.{fmt}"
                    )
                },
            }
        )
        with patch(
            "tooluniverse.dailymed_tool.requests.get",
            return_value=_page(_MAINTENANCE_PAGE),
        ):
            result = tool.run({"setid": _SETID})
        assert result["status"] == "error"
        assert "xml" not in result

    def test_a_body_that_is_not_an_spl_at_all_is_refused(self):
        tool = self._parser("DailyMed_parse_dosing", "parse_dosing")
        result = self._run(tool, _page("not xml at all", content_type="text/plain"))
        assert result["status"] == "error"
        assert "not an SPL document" in result["error"]

    def test_a_real_spl_still_parses(self):
        """The guard must not refuse the document it is protecting."""
        spl = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<document xmlns="urn:hl7-org:v3">'
            "<component><structuredBody><component><section>"
            '<code code="34084-4"/><text><paragraph>Headache was reported.'
            "</paragraph></text></section></component></structuredBody>"
            "</component></document>"
        )
        tool = self._parser(
            "DailyMed_parse_adverse_reactions", "parse_adverse_reactions"
        )
        result = self._run(tool, _page(spl, content_type="application/xml"))
        assert result["status"] == "success"


class TestOpenCRAVAT:
    def _tool(self, name, operation):
        return OpenCRAVATTool(
            {"name": name, "type": "OpenCRAVATTool", "fields": {"operation": operation}}
        )

    def test_annotate_says_the_service_is_down(self):
        tool = self._tool("OpenCRAVAT_annotate_variant", "annotate_variant")
        with patch(
            "tooluniverse.opencravat_tool.requests.get",
            return_value=_page(
                "<html><body>OpenCRAVAT is down for server maintenance.</body></html>",
                url="http://karchinlab-down.s3-website-us-east-1.amazonaws.com/",
            ),
        ):
            result = tool.run(
                {"chrom": "chr17", "pos": 7674220, "ref_base": "C", "alt_base": "T"}
            )
        assert result["status"] == "error"
        assert "Expecting value" not in result["error"]
        assert "down for maintenance" in result["error"]
        assert "No variant was annotated" in result["error"]

    def test_listing_annotators_says_the_same(self):
        tool = self._tool("OpenCRAVAT_list_annotators", "list_annotators")
        with patch(
            "tooluniverse.opencravat_tool.requests.get",
            return_value=_page(
                "<html><body>Down for maintenance</body></html>",
                url="http://karchinlab-down.s3-website-us-east-1.amazonaws.com/",
            ),
        ):
            result = tool.run({})
        assert result["status"] == "error"
        assert "Expecting value" not in result["error"]

    def test_a_json_answer_from_the_api_is_untouched(self):
        tool = self._tool("OpenCRAVAT_list_annotators", "list_annotators")
        response = MagicMock()
        response.status_code = 200
        response.url = "https://run.opencravat.org/submit/annotators"
        response.headers = {"content-type": "application/json"}
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "clinvar": {"title": "ClinVar", "description": "", "type": "annotator"}
        }
        with patch("tooluniverse.opencravat_tool.requests.get", return_value=response):
            result = tool.run({})
        assert result["status"] == "success"
        assert result["data"][0]["name"] == "clinvar"
