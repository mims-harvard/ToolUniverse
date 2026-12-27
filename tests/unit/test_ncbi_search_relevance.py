"""NCBI esearch answers newest first unless asked for relevance."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from tooluniverse.base_rest_tool import BaseRESTTool
from tooluniverse.medgen_tool import MedGenTool
from tooluniverse.pubmed_tool import PubMedRESTTool

pytestmark = pytest.mark.unit
DATA = Path(__file__).parents[2] / "src/tooluniverse/data"


def _config(file, name):
    return next(t for t in json.loads((DATA / file).read_text()) if t["name"] == name)


@pytest.mark.parametrize("arguments", [{}, {"sort": None}, {"sort": "relevance"}])
def test_pubmed_search_is_by_relevance_as_its_schema_says(arguments):
    """The schema calls relevance the default ranking."""
    tool = PubMedRESTTool(_config("pubmed_tools.json", "PubMed_search_articles"))
    params = tool._build_params({"query": "lecanemab early Alzheimer", **arguments})
    assert params["sort"] == "relevance"


def test_pubmed_keeps_the_sort_the_caller_chose():
    """Newest first stays available."""
    tool = PubMedRESTTool(_config("pubmed_tools.json", "PubMed_search_articles"))
    assert tool._build_params({"query": "x", "sort": "pub_date"})["sort"] == "pub_date"


def test_pubmed_lookups_by_pmid_send_no_sort():
    """efetch and elink have no sort of their own."""
    tool = PubMedRESTTool(_config("pubmed_tools.json", "PubMed_get_article"))
    assert "sort" not in tool._build_params({"pmid": "27633186"})


def test_gene_search_is_by_relevance():
    """'TP53 human' listed five unrelated new records and not TP53."""
    tool = BaseRESTTool(_config("ncbi_gene_tools.json", "NCBIGene_search"))
    assert tool._build_params({"term": "TP53 human"})["sort"] == "relevance"


def test_medgen_search_is_by_relevance():
    """'marfan syndrome' listed four other conditions before Marfan syndrome."""
    tool = MedGenTool(_config("medgen_tools.json", "MedGen_search_conditions"))
    tool._ncbi_get = Mock()
    tool._ncbi_get.return_value.json.return_value = {
        "esearchresult": {"idlist": [], "count": "0"}
    }
    tool.run({"query": "marfan syndrome"})
    assert tool._ncbi_get.call_args.args[1]["sort"] == "relevance"
