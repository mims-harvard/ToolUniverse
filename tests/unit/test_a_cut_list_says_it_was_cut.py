"""Two answers that hid what they lacked.

* `Pfam_get_family_detail` promised GO terms and always gave none: InterPro keeps
  them on the InterPro entry, not on the Pfam entry the tool read. Its description
  was cut at 2000 characters without saying so.
* `Hemolytik2_search_peptides` returned every match in one answer because the
  API does: `dataType=source&dataValue=Human` is 9,255 records and 3.7 MB
  (measured live 2026-12-24), which no agent context holds.
"""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.hemolytik2_tool import Hemolytik2SearchPeptidesTool
from tooluniverse.pfam_tool import PfamTool

pytestmark = pytest.mark.unit


GO = [{"identifier": "GO:0004930", "name": "G protein-coupled receptor activity"}]


def _pfam_detail(interpro, integrated="IPR000276"):
    """Run against the two entries; `interpro` is that entry's response."""
    pfam = MagicMock(status_code=200)
    pfam.json.return_value = {
        "metadata": {
            "accession": "PF00001",
            "name": {"name": "7 transmembrane receptor", "short": "7tm_1"},
            "description": [{"text": "x" * 2500}],
            "integrated": integrated,
            "go_terms": None,
        }
    }
    asked = []

    def get(url, **_kwargs):
        asked.append(url)
        return pfam if "/entry/pfam/" in url else interpro

    tool = PfamTool(
        {"name": "Pfam_get_family_detail", "fields": {"endpoint": "get_family_detail"}}
    )
    with patch("tooluniverse.pfam_tool.requests.get", side_effect=get):
        return tool.run({"pfam_accession": "PF00001"}), asked


def test_pfam_go_terms_come_from_the_interpro_entry():
    """InterPro answers go_terms null on every Pfam entry (PF00001 read as none)."""
    interpro = MagicMock(status_code=200)
    interpro.json.return_value = {"metadata": {"go_terms": GO}}
    result, asked = _pfam_detail(interpro)
    assert asked[1].endswith("/entry/interpro/IPR000276")
    assert result["data"]["go_terms"] == GO
    assert result["data"]["go_terms_total"] == 1
    assert "IPR000276" in result["metadata"]["go_terms_source"]
    assert len(result["data"]["description"]) == 2500


def test_pfam_go_terms_that_could_not_be_read_are_not_zero():
    down = MagicMock(status_code=500)
    down.raise_for_status.side_effect = requests.HTTPError("500")
    result, _ = _pfam_detail(down)
    assert result["status"] == "success"
    assert result["data"]["go_terms_total"] is None
    assert "not read" in result["metadata"]["go_terms_source"]


def test_a_pfam_family_outside_interpro_says_why_it_has_no_go_terms():
    result, asked = _pfam_detail(None, integrated=None)
    assert len(asked) == 1
    assert result["data"]["go_terms"] == []
    assert "not part of one" in result["metadata"]["go_terms_source"]


def _hemolytik_response(count):
    response = MagicMock(status_code=200, url="https://example.invalid/api.php")
    response.json.return_value = {
        "status": 200,
        "count": count,
        "data": [{"id": str(i), "seq": "AAA"} for i in range(count)],
    }
    return response


def test_hemolytik_returns_a_page_with_the_total_beside_it():
    """9,255 records in one body is not an answer; the total still is."""
    tool = Hemolytik2SearchPeptidesTool(
        {"name": "Hemolytik2_search_peptides", "type": "Hemolytik2SearchPeptidesTool"}
    )
    with patch(
        "tooluniverse.hemolytik2_tool.requests.get",
        return_value=_hemolytik_response(9255),
    ):
        result = tool.run({"dataType": "source", "dataValue": "Human", "limit": 3})

    assert len(result["data"]) == 3
    assert result["metadata"]["total_count"] == 9255
    assert result["metadata"]["records_matched"] == 9255
    assert result["metadata"]["has_more"] is True
    assert result["metadata"]["next_offset"] == 3
    assert result["metadata"]["result_set_complete"] is False


def test_hemolytik_offset_reaches_the_last_page():
    """The page the tool cut has to be walkable to the end."""
    tool = Hemolytik2SearchPeptidesTool(
        {"name": "Hemolytik2_search_peptides", "type": "Hemolytik2SearchPeptidesTool"}
    )
    with patch(
        "tooluniverse.hemolytik2_tool.requests.get",
        return_value=_hemolytik_response(10),
    ):
        result = tool.run(
            {"dataType": "source", "dataValue": "Human", "limit": 5, "offset": 8}
        )

    assert [row["id"] for row in result["data"]] == ["8", "9"]
    assert result["metadata"]["has_more"] is False
    assert result["metadata"]["next_offset"] is None
