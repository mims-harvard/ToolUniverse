"""Guard: Fatcat releases must carry the citation-completeness fields.

A Fatcat release detail page carries the standard Highwire ``citation_*`` meta
tags. The wrapper read `citation_author`, `citation_publication_date`,
`citation_doi`, `citation_journal_title`, `citation_publisher`, `abstract` and
`citation_pdf_url`, but dropped `citation_volume`, `citation_issue`,
`citation_first_page` and `citation_issn` -- the volume / issue / pages / ISSN a
reader needs to actually cite the paper the tool exists to find.

The detail HTML below is a real-shaped release page (DOI 10.1145/3286868,
Communications of the ACM 61(12):24-27). Each assertion fails pre-fix.
"""

import pathlib
from unittest.mock import Mock, patch

import pytest

from tooluniverse.fatcat_tool import FatcatMetadataParser, FatcatScholarTool

pytestmark = pytest.mark.unit

_DETAIL = (
    '<meta name="citation_title" content="Learning machine learning">'
    '<meta name="citation_author" content="Ted G. Lewis">'
    '<meta name="citation_publication_date" content="2018-11-20">'
    '<meta name="citation_journal_title" content="Communications of the ACM">'
    '<meta name="citation_publisher" content="Association for Computing Machinery">'
    '<meta name="citation_doi" content="10.1145/3286868">'
    '<meta name="citation_issn" content="0001-0782">'
    '<meta name="citation_volume" content="61">'
    '<meta name="citation_issue" content="12">'
    '<meta name="citation_first_page" content="24-27">'
)

_SEARCH = (
    "<html><body>"
    '<a href="/fatcat/release/id-0">A sufficiently long title here</a>'
    "</body></html>"
)


def _response(text="", status=200):
    response = Mock(status_code=status, text=text)
    response.raise_for_status.return_value = None
    return response


def test_parser_captures_volume_issue_pages_issn():
    """The meta-tag parser must read the citation-completeness fields."""
    parser = FatcatMetadataParser()
    parser.feed(_DETAIL)
    assert parser.metadata.get("volume") == "61"
    assert parser.metadata.get("issue") == "12"
    assert parser.metadata.get("pages") == "24-27"
    assert parser.metadata.get("issn") == "0001-0782"


def test_search_result_surfaces_citation_fields():
    """A returned release must carry volume/issue/pages/issn, not drop them."""
    tool = FatcatScholarTool({"name": "Fatcat_search_scholar"})
    with patch(
        "tooluniverse.fatcat_tool.requests.get",
        side_effect=[_response(_SEARCH), _response(_DETAIL)],
    ):
        out = tool.run({"query": "machine learning", "max_results": 1})

    assert out["status"] == "success"
    row = out["data"][0]
    assert row["metadata_complete"] is True
    assert row["volume"] == "61"
    assert row["issue"] == "12"
    assert row["pages"] == "24-27"
    assert row["issn"] == "0001-0782"
    # Fields it already carried are still there.
    assert row["doi"] == "10.1145/3286868"
    assert row["journal"] == "Communications of the ACM"


def test_source_reads_the_restored_fields():
    """Source anchors absent pre-fix: restoring the old selection turns red."""
    src = (
        pathlib.Path(__file__).resolve().parents[2]
        / "src"
        / "tooluniverse"
        / "fatcat_tool.py"
    ).read_text()
    for anchor in (
        "citation_volume",
        "citation_issue",
        "citation_first_page",
        "citation_issn",
        'metadata.get("volume")',
        'metadata.get("issn")',
    ):
        assert anchor in src, anchor
