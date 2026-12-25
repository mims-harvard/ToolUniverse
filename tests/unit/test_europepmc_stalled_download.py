"""A stalled Europe PMC download must not hold an article NCBI has as well."""

import threading
from types import FunctionType
from unittest.mock import Mock, patch

import pytest
import requests

import tooluniverse.europe_pmc_tool as epmc

pytestmark = pytest.mark.unit
EUROPE = "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC1/fullTextXML"


def _page(text, status=200):
    return Mock(status_code=status, text=text, headers={}, url="https://example.test")


def _fetch(europe, ncbi, pmcid="PMC1", patience=0.05):
    def answer(session, method, url, **kwargs):
        source = europe if url == EUROPE else ncbi
        return source() if isinstance(source, FunctionType) else source

    with (
        patch.object(epmc, "request_with_retry", side_effect=answer),
        patch.object(epmc, "_EUROPE_PMC_PATIENCE_S", patience, create=True),
    ):
        return epmc._fetch_fulltext_with_trace(
            Mock(), europe_fulltext_xml_url=EUROPE, pmcid=pmcid, timeout=5
        )


def test_ncbi_answers_while_europe_pmc_stalls():
    """The same 170 kB took 1 s one time and 103 s another."""
    release = threading.Event()

    def stalled():
        release.wait(10)
        return _page("<article>late</article>")

    result = _fetch(stalled, _page("<article>NCBI</article>"))
    release.set()
    assert result["content"] == "<article>NCBI</article>"
    assert "no answer" in result["trace"][0]["note"]


def test_a_late_europe_pmc_answer_is_used_if_ncbi_has_none():
    """Asking elsewhere must not lose an article only Europe PMC has."""
    release = threading.Event()

    def slow():
        release.wait(10)
        return _page("<article>late</article>")

    def nothing():
        release.set()
        return _page("", 404)

    result = _fetch(slow, nothing)
    assert result["ok"] and result["content"] == "<article>late</article>"


def test_a_quick_europe_pmc_answer_is_used_as_before():
    """NCBI is not asked."""

    def not_asked():
        raise AssertionError

    result = _fetch(_page("<article>EPMC</article>"), not_asked, patience=5)
    assert result["source"] == "Europe PMC fullTextXML"


def _refused():
    raise requests.ConnectionError("refused")


def test_europe_pmc_being_down_leaves_ncbi():
    """The error used to end the call."""
    assert _fetch(_refused, _page("<article>NCBI</article>"))["ok"]


def test_with_no_pmc_id_the_error_is_still_reported():
    """There is nowhere else to ask."""
    with pytest.raises(requests.ConnectionError):
        _fetch(_refused, _page(""), pmcid=None)


def test_an_article_from_ncbi_is_read_like_one_from_europe_pmc():
    """Its namespace left title, abstract and sections empty."""
    article = """<article{} xmlns:xlink="http://www.w3.org/1999/xlink"><front>
      <article-meta><title-group><article-title>A trial</article-title></title-group>
      <abstract><p>It worked.</p></abstract></article-meta></front>
      <body><sec><title>Results</title><p>Seen <ext-link xlink:href="x">here</ext-link>.
      </p></sec></body></article>"""
    oai = (
        '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><GetRecord><record>'
        "<metadata>"
        + article.format(' xmlns="https://jats.nlm.nih.gov/ns/archiving/1.4/"')
        + "</metadata></record></GetRecord></OAI-PMH>"
    )
    tool = epmc.EuropePMCStructuredFullTextTool({"name": "EuropePMC_get_full_text"})
    answers = []
    for europe, ncbi in ((_page(article.format("")), None), (_page("", 404), oai)):
        with patch.object(
            epmc,
            "request_with_retry",
            side_effect=lambda s, m, url, e=europe, n=ncbi, **k: (
                e if "ebi.ac.uk" in url else _page(n)
            ),
        ):
            answers.append(tool.run({"pmcid": "PMC1"})["data"])
    assert answers[0]["title"] == "A trial"
    assert answers[1] == answers[0]


def test_a_late_europe_pmc_answer_is_used_if_ncbi_is_down():
    """NCBI's connection error ended the call with Europe PMC still sending."""
    release = threading.Event()

    def slow():
        release.wait(10)
        return _page("<article>late</article>")

    def down():
        release.set()
        raise requests.ConnectionError("down")

    assert _fetch(slow, down)["content"] == "<article>late</article>"


@pytest.mark.parametrize(
    "europe,ncbi",
    [
        (_refused, _page("", 404)),
        (_page("", 404), _refused),
        (_page("", 503), _page("", 404)),
    ],
)
def test_a_source_that_did_not_answer_is_not_a_missing_article(europe, ncbi):
    """'The article may not be open access' would be a guess."""
    tool = epmc.EuropePMCStructuredFullTextTool({"name": "EuropePMC_get_full_text"})
    with patch.object(
        epmc, "_fetch_fulltext_with_trace", return_value=_fetch(europe, ncbi)
    ):
        error = tool.run({"pmcid": "PMC1"})["error"]
    assert "did not answer" in error
    assert "open access" not in error


def test_an_article_no_source_has_is_still_reported_as_unavailable():
    """Both sources answered."""
    assert _fetch(_page("", 404), _page("", 404))["unanswered"] is False


def test_back_matter_of_ncbis_copy_is_kept():
    """AlphaFold's data availability and competing interests were missing."""
    tool = epmc.EuropePMCStructuredFullTextTool({"name": "EuropePMC_get_full_text"})
    sections = tool._parse_article_xml(
        """<article><body><sec><title>Results</title><p>Seen.</p></sec></body><back>
        <ack><title>Thanks</title> <p>To B.</p></ack><notes><title>Data availability
        </title><p>In the PDB.</p></notes><ref-list><title>References</title></ref-list>
        </back></article>"""
    )["sections"]
    assert sections["acknowledgments"] == "Thanks To B."
    assert [s["title"] for s in sections["other_sections"]] == ["Data availability"]
