"""Regression guard: when DailyMedSPLParserTool resolves a fuzzy drug_name
to a setid, the name search (spls.json?drug_name=...&pagesize=1) matches many
same-named SPLs (confirmed live: "aspirin" -> 1058 distinct manufacturer /
version SPLs) and the tool trusts the first hit. A bare setid in the response
does not reveal that the selection was one of N records, nor which label was
chosen. The tool now discloses the chosen SPL's title and the total match
count in metadata so the caller can see which record was used.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.dailymed_tool import DailyMedSPLParserTool

pytestmark = pytest.mark.unit

_SPL_XML = """<?xml version="1.0"?>
<document xmlns="urn:hl7-org:v3">
  <component><structuredBody>
    <component><section>
      <code code="34068-7"/>
      <text><paragraph>Take as directed.</paragraph></text>
    </section></component>
  </structuredBody></component>
</document>
"""


def _tool():
    return DailyMedSPLParserTool(
        {"name": "DailyMed_parse_dosing", "parameter": {"properties": {}}}
    )


def _fake_get(url, *args, **kwargs):
    resp = MagicMock()
    resp.status_code = 200
    if "spls.json" in url:
        resp.json.return_value = {
            "data": [
                {
                    "setid": "075b103e-0bb4-4b7a-ac0e-5645bcbd0a07",
                    "title": "BAYER LOW DOSE (ASPIRIN) TABLET [BAYER HEALTHCARE LLC.]",
                    "spl_version": 9,
                }
            ],
            "metadata": {"total_elements": 1058},
        }
    else:
        resp.text = _SPL_XML
    return resp


def test_resolved_setid_discloses_chosen_spl_title_and_match_count():
    tool = _tool()
    with patch("tooluniverse.dailymed_tool.requests.get", side_effect=_fake_get):
        result = tool.run({"operation": "parse_dosing", "drug_name": "aspirin"})

    assert result["status"] == "success"
    md = result["metadata"]
    # The arbitrarily-chosen SPL is disclosed by title ...
    assert (
        md["resolved_spl_title"]
        == "BAYER LOW DOSE (ASPIRIN) TABLET [BAYER HEALTHCARE LLC.]"
    )
    # ... and the caller can see it was 1 of many same-named SPLs.
    assert md["drug_name_match_count"] == 1058
    assert md["setid"] == "075b103e-0bb4-4b7a-ac0e-5645bcbd0a07"


def test_direct_setid_does_not_add_resolution_metadata():
    """When the caller supplies setid directly there is no name resolution,
    so the disclosure keys must not appear (they would be misleading)."""
    tool = _tool()
    with patch("tooluniverse.dailymed_tool.requests.get", side_effect=_fake_get):
        result = tool.run({"operation": "parse_dosing", "setid": "fake-setid"})

    assert result["status"] == "success"
    assert "resolved_spl_title" not in result["metadata"]
    assert "drug_name_match_count" not in result["metadata"]
