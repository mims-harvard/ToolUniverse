"""Guard: ArXiv_search_papers must not drop the published-version metadata.

The arXiv Atom feed returns XML, so the repo's upstream field-coverage
detector cannot see it -- it only records JSON responses. A hand audit of a
real entry showed the wrapper returned only the primary `category` and the
html `url`, dropping every other field arXiv sends in its own schema
namespace: the published DOI, the journal reference, the author comment, the
cross-listed categories, the arXiv identifier itself, and the direct PDF link.

For a literature/citation tool these are the substance, not list-row trimming:
the DOI is the cross-database join key, `journal_ref` is whether and where the
preprint was published, `arxiv_id` is the record's own key, and `pdf_url` is
the handle the companion ArXiv_get_pdf_snippets tool needs. Each field below is
asserted against a real Atom entry (the gravitational-wave detection paper,
arXiv:1602.03837, published in Phys. Rev. Lett.) and names why it matters.

The fixture is a trimmed copy of the live `export.arxiv.org/api/query`
response, so the test runs offline while still measuring the wrapper against
the shape arXiv actually sends.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

from tooluniverse.arxiv_tool import ArXivTool

# A real arXiv Atom entry (1602.03837), trimmed to the elements under audit.
# doi/journal_ref/comment live in the arXiv schema namespace; the paper is
# cross-listed (gr-qc + astro-ph.HE); two <link>s distinguish html from pdf.
_ATOM_FIXTURE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<feed xmlns="http://www.w3.org/2005/Atom" '
    'xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/" '
    'xmlns:arxiv="http://arxiv.org/schemas/atom">'
    "<opensearch:totalResults>1</opensearch:totalResults>"
    "<opensearch:startIndex>0</opensearch:startIndex>"
    "<opensearch:itemsPerPage>1</opensearch:itemsPerPage>"
    "<entry>"
    "<id>http://arxiv.org/abs/1602.03837v1</id>"
    "<updated>2016-02-11T19:26:44Z</updated>"
    "<published>2016-02-11T19:26:44Z</published>"
    "<title>Observation of Gravitational Waves from a Binary Black Hole Merger</title>"
    "<summary>On September 14, 2015 the two LIGO detectors observed a signal.</summary>"
    "<author><name>The LIGO Scientific Collaboration</name></author>"
    '<arxiv:doi xmlns:arxiv="http://arxiv.org/schemas/atom">'
    "10.1103/PhysRevLett.116.061102</arxiv:doi>"
    '<link title="doi" href="http://dx.doi.org/10.1103/PhysRevLett.116.061102" '
    'rel="related"/>'
    '<arxiv:comment xmlns:arxiv="http://arxiv.org/schemas/atom">'
    "16 pages, 4 figures</arxiv:comment>"
    '<arxiv:journal_ref xmlns:arxiv="http://arxiv.org/schemas/atom">'
    "Phys. Rev. Lett. 116, 061102 (2016)</arxiv:journal_ref>"
    '<link href="http://arxiv.org/abs/1602.03837v1" rel="alternate" type="text/html"/>'
    '<link title="pdf" href="http://arxiv.org/pdf/1602.03837v1" rel="related" '
    'type="application/pdf"/>'
    '<arxiv:primary_category xmlns:arxiv="http://arxiv.org/schemas/atom" '
    'term="gr-qc" scheme="http://arxiv.org/schemas/atom"/>'
    '<category term="gr-qc" scheme="http://arxiv.org/schemas/atom"/>'
    '<category term="astro-ph.HE" scheme="http://arxiv.org/schemas/atom"/>'
    "</entry>"
    "</feed>"
)


def _tool():
    return ArXivTool(
        {
            "name": "ArXiv_search_papers",
            "type": "ArXivTool",
            "parameter": {"type": "object", "properties": {}, "required": []},
        }
    )


def _run_fixture():
    response = MagicMock(status_code=200)
    response.text = _ATOM_FIXTURE
    tool = _tool()
    with (
        patch.object(tool, "_respect_rate_limit"),
        patch("tooluniverse.arxiv_tool.request_with_retry", return_value=response),
    ):
        result = tool.run({"query": "gravitational waves", "limit": 1})
    assert result["status"] == "success"
    return result["data"][0]


# Each field is the substance of the answer, not list-row trimming.
# field -> (expected value, why it is the substance)
_PROMISED_FIELDS = {
    # The cross-database join key; without it a published paper cannot be
    # deduped against PubMed/Crossref/OpenAlex or verified by verify-references.
    "doi": "10.1103/PhysRevLett.116.061102",
    # Whether and where the preprint was published -- the one fact that tells a
    # published paper from an unpublished preprint.
    "journal_ref": "Phys. Rev. Lett. 116, 061102 (2016)",
    # The record's own identifier (with version); previously only embedded in
    # the url, forcing the caller to string-parse it.
    "arxiv_id": "1602.03837v1",
    # The handle the companion ArXiv_get_pdf_snippets tool consumes.
    "pdf_url": "http://arxiv.org/pdf/1602.03837v1",
    # Author notes (page/figure counts, "in press", conference acceptance).
    "comment": "16 pages, 4 figures",
}


def test_search_record_carries_promised_bibliographic_fields():
    record = _run_fixture()
    for field, expected in _PROMISED_FIELDS.items():
        assert record.get(field) == expected, (
            f"{field} was dropped from the arXiv record "
            f"(expected {expected!r}, got {record.get(field)!r})"
        )


def test_search_record_keeps_all_categories_not_just_primary():
    record = _run_fixture()
    # The primary category stays in `category` for back-compat; the full
    # cross-listing is new and must include both subjects.
    assert record["category"] == "gr-qc"
    assert record["categories"] == ["gr-qc", "astro-ph.HE"]


def test_unpublished_preprint_fields_are_null_not_absent():
    """A preprint with no DOI/journal_ref must report null, not drop the key.

    A missing key reads as "not asked for"; an explicit null reads as "asked,
    and this preprint has not been published" -- the distinction the fix is
    about.
    """
    response = MagicMock(status_code=200)
    response.text = (
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:arxiv="http://arxiv.org/schemas/atom">'
        "<entry>"
        "<id>http://arxiv.org/abs/1707.06347v2</id>"
        "<title>Proximal Policy Optimization Algorithms</title>"
        "<summary>We propose a new family of policy gradient methods.</summary>"
        "<author><name>John Schulman</name></author>"
        '<link href="http://arxiv.org/abs/1707.06347v2" rel="alternate" '
        'type="text/html"/>'
        '<category term="cs.LG" scheme="http://arxiv.org/schemas/atom"/>'
        "</entry>"
        "</feed>"
    )
    tool = _tool()
    with (
        patch.object(tool, "_respect_rate_limit"),
        patch("tooluniverse.arxiv_tool.request_with_retry", return_value=response),
    ):
        record = tool.run({"query": "ppo", "limit": 1})["data"][0]
    for field in ("doi", "journal_ref", "comment", "pdf_url"):
        assert field in record, f"{field} key must be present even when empty"
        assert record[field] is None, (
            f"{field} should be null for an unpublished preprint"
        )
    assert record["arxiv_id"] == "1707.06347v2"


def test_source_reads_the_arxiv_schema_fields():
    """Source anchors: the extraction must be in the wrapper.

    Counted 0 in the parent commit for each anchor, so these guard the fix
    rather than passing vacuously against the unfixed file.
    """
    src_text = (
        Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "arxiv_tool.py"
    ).read_text()
    assert 'findtext("arxiv:doi"' in src_text
    assert 'findtext("arxiv:journal_ref"' in src_text
    assert 'findall("atom:category"' in src_text
    assert "application/pdf" in src_text
