"""Plant Reactome with its search index down; CancerVar without a record."""

import json
from unittest.mock import patch

import pytest
import requests

from tooluniverse.cancervar_tool import CancerVarTool
from tooluniverse.plant_reactome_tool import PlantReactomeTool

pytestmark = pytest.mark.unit


def _reply(body, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    return response


def _search(index_answer, **arguments):
    asked = []

    def get(url, params=None, **_kwargs):
        asked.append(params)
        if url.endswith("/search/query"):
            if isinstance(index_answer, Exception):
                raise index_answer
            return index_answer
        if url.endswith("/species/all"):
            return _reply(
                [
                    {"displayName": "Oryza sativa", "taxId": "4530"},
                    {"displayName": "Arabidopsis thaliana", "taxId": "3702"},
                ]
            )
        code = "OSA" if params["species"] == "4530" else "ATH"
        return _reply(
            [
                {"stId": f"R-{code}-1", "displayName": "Flavonoid biosynthesis"},
                {"stId": f"R-{code}-2", "displayName": "Photorespiration"},
            ]
        )

    with patch("tooluniverse.plant_reactome_tool.requests.get", side_effect=get):
        tool = PlantReactomeTool({"name": "p", "fields": {"action": "search"}})
        return tool.run(arguments)


@pytest.mark.parametrize(
    "index_answer",
    [_reply("Solr exception", 500), requests.exceptions.ReadTimeout()],
    ids=["HTTP 500", "timeout"],
)
def test_pathway_names_are_searched_when_the_index_is_down(index_answer):
    result = _search(index_answer, query="biosynthesis flavonoid")
    assert [row["stId"] for row in result["data"]] == ["R-OSA-1"]
    assert result["metadata"]["species_searched"] == "Oryza sativa"
    assert "out of order" in result["metadata"]["note"]


def test_the_species_is_honoured_and_an_unknown_one_refused():
    down = _reply("Solr exception", 500)
    result = _search(down, query="flavonoid", species="arabidopsis thaliana")
    assert [row["stId"] for row in result["data"]] == ["R-ATH-1"]
    result = _search(down, query="flavonoid", species="Homo sapiens")
    assert result["status"] == "error"


def test_a_working_index_is_used():
    entry = {"stId": "R-OSA-9", "name": "x", "species": ["Oryza sativa"]}
    answer = _reply({"results": [{"entries": [entry]}], "numberOfMatches": 1})
    assert _search(answer, query="x")["data"][0]["stId"] == "R-OSA-9"


@pytest.mark.parametrize("body", ["", "This variant does not have an interpretation"])
def test_cancervar_without_a_record_says_so(body):
    with patch("tooluniverse.cancervar_tool.requests.get", return_value=_reply(body)):
        result = CancerVarTool({"name": "c"}).run(
            {"chrom": "7", "pos": 140453137, "ref": "C", "alt": "T"}
        )
    assert result["status"] == "error"
    assert "holds no interpretation" in result["error"]
    assert "Expecting value" not in result["error"]


def test_a_query_without_searchable_words_does_not_match_every_pathway():
    result = _search(_reply("Solr exception", 500), query="\u5149\u5408\u4f5c\u7528")
    assert result["status"] == "error"
