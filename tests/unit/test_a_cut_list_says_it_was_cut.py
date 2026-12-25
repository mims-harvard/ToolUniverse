"""Two answers were cut to a constant and neither said so.

* `Pfam_get_family_detail` returned `go_terms[:20]` and `description[:2000]`.
  A family with 40 GO annotations looked like a family with exactly 20, and a
  long description ended mid-sentence.
* `Hemolytik2_search_peptides` returned every match in one answer because the
  API does: `dataType=source&dataValue=Human` is 9,255 records and 3.7 MB
  (measured live 2026-12-24), which no agent context holds.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.hemolytik2_tool import Hemolytik2SearchPeptidesTool
from tooluniverse.pfam_tool import PfamTool

pytestmark = pytest.mark.unit


def test_pfam_family_detail_says_how_many_go_terms_were_cut():
    """20 of 40 GO terms must not look like all 40."""
    payload = {
        "metadata": {
            "accession": "PF00001",
            "name": {"name": "7 transmembrane receptor", "short": "7tm_1"},
            "type": "family",
            "description": [{"text": "x" * 2500}],
            "counters": {},
            "go_terms": [{"identifier": "GO:%07d" % i} for i in range(40)],
        }
    }
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    response.raise_for_status.return_value = None

    tool = PfamTool(
        {"name": "Pfam_get_family_detail", "fields": {"endpoint": "get_family_detail"}}
    )
    with patch("tooluniverse.pfam_tool.requests.get", return_value=response):
        result = tool.run({"pfam_accession": "PF00001"})

    assert result["status"] == "success"
    assert len(result["data"]["go_terms"]) == 20
    assert result["data"]["go_terms_total"] == 40
    assert result["metadata"]["go_terms_truncated"] is True
    assert result["metadata"]["description_truncated"] is True
    assert result["metadata"]["description_full_length"] == 2500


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
