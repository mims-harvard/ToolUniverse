"""A PMC ID or DOI given as a PMID must not come back as other people's papers."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse.epmc_annotations_tool import EPMCAnnotationsTool
from tooluniverse.pmid_rest_tool import PMIDRESTTool
from tooluniverse.pubmed_tool import PubMedRESTTool

pytestmark = pytest.mark.unit
DATA = Path(__file__).parents[2] / "src/tooluniverse/data"
NOT_PMIDS = ["PMC5648049", "10.1056/NEJMoa1607141", "27633186, PMC5648049", "Marso"]
PUBMED = [
    "PubMed_get_article",
    "PubMed_get_related",
    "PubMed_get_cited_by",
    "PubMed_get_links",
]
REST = [
    ("icite_tools.json", "iCite_get_publications", "pmids"),
    ("pubtator3_ext_tools.json", "PubTator3_get_annotations", "pmids"),
    ("europepmc_citations_tools.json", "EPMC_get_citations", "pmid"),
    ("europepmc_citations_tools.json", "EPMC_get_references", "pmid"),
    ("europepmc_citations_tools.json", "EuropePMC_get_article_datalinks", "pmid"),
]


def _config(file, name):
    return next(t for t in json.loads((DATA / file).read_text()) if t["name"] == name)


@pytest.mark.parametrize("name", PUBMED)
@pytest.mark.parametrize("value", NOT_PMIDS)
@patch("tooluniverse.pubmed_tool.request_with_retry")
def test_pubmed_refuses_what_is_not_a_pmid(request, value, name):
    """NCBI strips the letters: PMC5648049 fetched PMID 5648049, a 1968 paper."""
    result = PubMedRESTTool(_config("pubmed_tools.json", name)).run({"pmid": value})
    assert result["status"] == "error"
    assert "PubMed_search_articles" in result["error"]
    request.assert_not_called()


@pytest.mark.parametrize("file,name,key", REST)
@pytest.mark.parametrize("value", NOT_PMIDS)
@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_rest_tools_refuse_what_is_not_a_pmid(request, value, file, name, key):
    """iCite answered with PMIDs 1, 2, 3; Europe PMC with zero citations."""
    result = PMIDRESTTool(_config(file, name)).run({key: value})
    assert result["status"] == "error"
    assert "PubMed_search_articles" in result["error"]
    request.assert_not_called()


@pytest.mark.parametrize("file,name,key", REST)
def test_the_configs_use_the_checking_class(file, name, key):
    """The check lives in the class, so the config has to name it."""
    config = _config(file, name)
    assert config["type"] == "PMIDRESTTool"
    assert config["fields"]["pmid_params"] == [key]


@pytest.mark.parametrize("file,name,key", REST[2:])
@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_europe_pmc_takes_one_pmid(request, file, name, key):
    """It answers '27633186,37952131' with 0 citations; the first alone has 5169."""
    result = PMIDRESTTool(_config(file, name)).run({key: "27633186, 37952131"})
    assert result["status"] == "error"
    assert "one PMID per call" in result["error"]
    request.assert_not_called()


@pytest.mark.parametrize("file,name,key", REST[:2])
@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_lists_of_pmids_are_sent_where_the_service_takes_them(request, file, name, key):
    """iCite and PubTator3 take several, separated by commas."""
    PMIDRESTTool(_config(file, name)).run({key: "PMID: 27633186; 37952131"})
    assert "27633186,37952131" in str(request.call_args)


@pytest.mark.parametrize(
    "value,sent",
    [
        (27633186, "27633186"),
        (" 27633186 ", "27633186"),
        ("PMID: 27633186", "27633186"),
        ("PMID27633186", "27633186"),
        ("https://pubmed.ncbi.nlm.nih.gov/27633186/", "27633186"),
        ("27633186, 37952131", "27633186,37952131"),
        ("PMID 27633186; PMID 37952131", "27633186,37952131"),
    ],
)
def test_the_usual_ways_to_write_a_pmid_work(value, sent):
    """People paste PMIDs with their label or as a link."""
    tool = PubMedRESTTool(_config("pubmed_tools.json", "PubMed_get_article"))
    assert tool._build_params({"pmid": value})["id"] == sent


@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_datalinks_still_take_ids_of_other_sources(request):
    """With source=PMC the id is a PMC ID."""
    config = _config(
        "europepmc_citations_tools.json", "EuropePMC_get_article_datalinks"
    )
    PMIDRESTTool(config).run({"pmid": "PMC5648049", "source": "PMC"})
    assert "/PMC/PMC5648049/" in request.call_args.args[2]


@patch("tooluniverse.epmc_annotations_tool.requests.get")
def test_annotations_take_a_pmc_id_in_either_place(get):
    """These tools look articles up by PMC ID too."""
    get.return_value.json.return_value = []
    config = _config("epmc_annotations_tools.json", "EPMC_get_article_genes")
    EPMCAnnotationsTool(config).run({"pmid": "PMC5648049"})
    assert "PMC:5648049" in str(get.call_args)


@pytest.mark.parametrize(
    "query,term",
    [
        ("PMID 27633186", "27633186[uid]"),
        ("PMID: 27633186", "PMID: 27633186"),
        ("semaglutide AND PMID 27633186", "semaglutide AND 27633186[uid]"),
        ("PMID 27633186[uid]", "PMID 27633186[uid]"),
        ("10.1038/s41586-021-03819-2", "10.1038/s41586-021-03819-2[doi]"),
        ("doi: 10.1056/NEJMoa1607141", "10.1056/NEJMoa1607141[doi]"),
        ("https://doi.org/10.1056/NEJMoa1607141", "10.1056/NEJMoa1607141[doi]"),
        ("CYP3A5-guided dosing", "CYP3A5 guided dosing"),
    ],
)
def test_searching_for_an_identifier_finds_that_article(query, term):
    """'PMID 27633186' found 7169 other papers; a DOI with a hyphen found none."""
    tool = PubMedRESTTool(_config("pubmed_tools.json", "PubMed_search_articles"))
    assert tool._build_params({"query": query})["term"] == term
