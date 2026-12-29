"""Regressions for complete PubMed author lists."""

from unittest.mock import Mock

import pytest

from tooluniverse.pubmed_tool import PubMedRESTTool

pytestmark = pytest.mark.unit


def _tool():
    return PubMedRESTTool(
        {
            "name": "PubMed_get_article",
            "fields": {
                "endpoint": "https://example.test/efetch.fcgi",
                "db": "pubmed",
                "retmode": "xml",
            },
            "parameter": {"properties": {}},
        }
    )


def test_esummary_discloses_the_full_author_count(monkeypatch):
    authors = [{"name": f"Author {index}"} for index in range(12)]
    response = Mock(status_code=200)
    response.json.return_value = {
        "result": {"123": {"title": "Consortium study", "authors": authors}}
    }
    monkeypatch.setattr(
        "tooluniverse.pubmed_tool.request_with_retry",
        lambda *args, **kwargs: response,
    )
    tool = _tool()
    monkeypatch.setattr(tool, "_enforce_rate_limit", lambda *args: None)

    result = tool._fetch_summaries(["123"])

    # Search results echo the first 5 names to bound payload size; the full
    # count and the truncation flag make the cut visible.
    assert result["data"][0]["authors"] == [x["name"] for x in authors[:5]]
    assert result["data"][0]["author_count"] == 12
    assert result["data"][0]["authors_truncated"] is True


def test_efetch_keeps_all_authors_collective_names_and_affiliations():
    author_xml = "".join(
        f"""
        <Author>
          <LastName>Author{index}</LastName><ForeName>Person</ForeName>
          <AffiliationInfo><Affiliation>Institute {index}A</Affiliation></AffiliationInfo>
          <AffiliationInfo><Affiliation>Institute {index}B</Affiliation></AffiliationInfo>
        </Author>
        """
        for index in range(11)
    )
    xml = f"""
    <PubmedArticleSet><PubmedArticle><MedlineCitation>
      <PMID>123</PMID><Article><ArticleTitle>Large collaboration</ArticleTitle>
      <AuthorList>{author_xml}<Author><CollectiveName>Example Consortium</CollectiveName></Author></AuthorList>
      <Journal><Title>Example Journal</Title></Journal>
    </Article></MedlineCitation></PubmedArticle></PubmedArticleSet>
    """
    response = Mock(text=xml, url="https://example.test/efetch.fcgi?id=123")

    result = _tool()._parse_efetch_xml(response)

    assert result["data"]["author_count"] == 12
    names = {a["number"]: a["name"] for a in result["data"]["affiliations"]}

    # Every author keeps their own affiliations, not the first author's and not
    # the article's whole set: resolve the numbers back for all of them.
    resolved = {
        author["name"]: [names[number] for number in author["affiliation_numbers"]]
        for author in result["data"]["authors"]
        if "affiliation_numbers" in author
    }
    assert resolved == {
        f"Author{index} Person": [f"Institute {index}A", f"Institute {index}B"]
        for index in range(11)
    }

    # A collective author carries no affiliation and gets no numbers at all,
    # rather than inheriting the preceding author's.
    assert result["data"]["authors"][-1] == {"name": "Example Consortium"}


def test_an_affiliation_shared_by_every_author_is_given_once():
    """Three trial reports came to 82,000 characters, 74,000 of them repeats."""
    block = "From the Research Medical Center (A.A.), and Example University (B.B.)"
    author_xml = "".join(
        f"""<Author><LastName>{name}</LastName>
        <AffiliationInfo><Affiliation>{block}</Affiliation></AffiliationInfo></Author>"""
        for name in ("Aa", "Bb", "Cc")
    )
    response = Mock(
        text=f"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID>
        <Article><AuthorList>{author_xml}</AuthorList></Article>
        </MedlineCitation></PubmedArticle></PubmedArticleSet>""",
        url="https://example.test",
    )

    data = _tool()._parse_efetch_xml(response)["data"]

    assert data["affiliations"] == [{"number": 1, "name": block}]
    assert [a["affiliation_numbers"] for a in data["authors"]] == [[1], [1], [1]]


# Verbatim from the efetch XML of PMID 34265844 (AlphaFold, Nature 2021): all
# but one of its 34 authors are at DeepMind, and Steinegger is at neither of
# the two addresses around him. Recorded so the mapping is pinned against the
# record itself rather than against a hand-made example.
_ALPHAFOLD_AUTHORS = """
<Author ValidYN="Y" EqualContrib="Y"><LastName>Jumper</LastName><ForeName>John</ForeName>
  <AffiliationInfo><Affiliation>DeepMind, London, UK. jumper@deepmind.com.</Affiliation></AffiliationInfo></Author>
<Author ValidYN="Y" EqualContrib="Y"><LastName>Evans</LastName><ForeName>Richard</ForeName>
  <AffiliationInfo><Affiliation>DeepMind, London, UK.</Affiliation></AffiliationInfo></Author>
<Author ValidYN="Y"><LastName>Steinegger</LastName><ForeName>Martin</ForeName>
  <AffiliationInfo><Affiliation>School of Biological Sciences, Seoul National University, Seoul, South Korea.</Affiliation></AffiliationInfo>
  <AffiliationInfo><Affiliation>Artificial Intelligence Institute, Seoul National University, Seoul, South Korea.</Affiliation></AffiliationInfo></Author>
<Author ValidYN="Y" EqualContrib="Y"><LastName>Hassabis</LastName><ForeName>Demis</ForeName>
  <AffiliationInfo><Affiliation>DeepMind, London, UK. dhcontact@deepmind.com.</Affiliation></AffiliationInfo></Author>
"""


def test_a_recorded_record_maps_each_author_to_their_own_affiliation():
    response = Mock(
        text=f"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>34265844</PMID>
        <Article><AuthorList CompleteYN="Y">{_ALPHAFOLD_AUTHORS}</AuthorList></Article>
        </MedlineCitation></PubmedArticle></PubmedArticleSet>""",
        url="https://example.test",
    )

    data = _tool()._parse_efetch_xml(response)["data"]

    names = {a["number"]: a["name"] for a in data["affiliations"]}
    assert {
        author["name"]: [names[number] for number in author["affiliation_numbers"]]
        for author in data["authors"]
    } == {
        "Jumper John": ["DeepMind, London, UK. jumper@deepmind.com."],
        "Evans Richard": ["DeepMind, London, UK."],
        "Steinegger Martin": [
            "School of Biological Sciences, Seoul National University, Seoul, South Korea.",
            "Artificial Intelligence Institute, Seoul National University, Seoul, South Korea.",
        ],
        "Hassabis Demis": ["DeepMind, London, UK. dhcontact@deepmind.com."],
    }
    assert data["authors_truncated"] is False


def test_efetch_discloses_an_author_list_medline_cut_short():
    """PMID 9566217 lists 25 names under AuthorList CompleteYN="N"."""

    def _data(author_list_attrs):
        response = Mock(
            text=f"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>9566217</PMID>
            <Article><AuthorList {author_list_attrs}>
              <Author><LastName>Ferrari</LastName><ForeName>I</ForeName>
                <AffiliationInfo><Affiliation>INGEBI, Buenos Aires, Argentina.</Affiliation></AffiliationInfo></Author>
              <Author><LastName>Lorenzi</LastName><ForeName>H</ForeName></Author>
            </AuthorList></Article>
            </MedlineCitation></PubmedArticle></PubmedArticleSet>""",
            url="https://example.test",
        )
        return _tool()._parse_efetch_xml(response)["data"]

    cut = _data('CompleteYN="N"')
    assert cut["author_count"] == 2
    assert cut["authors_truncated"] is True

    # An author the record gives no affiliation for gets no numbers, rather
    # than the affiliation of the author before them.
    assert cut["authors"][1] == {"name": "Lorenzi H"}

    assert _data('CompleteYN="Y"')["authors_truncated"] is False
