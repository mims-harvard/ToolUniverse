import json
from unittest.mock import Mock, patch

import pytest

from tooluniverse.openaire_dataset_tool import OpenAIREDatasetTool
from tooluniverse.openaire_tool import OpenAIRETool


def _config():
    with open("src/tooluniverse/data/openaire_dataset_tools.json") as handle:
        return json.load(handle)[0]


RECORD = {
    "mainTitle": "Dataset",
    "type": "dataset",
    "descriptions": ["About it"],
    "authors": [{"fullName": "Doe, Jane"}],
    "publicationDate": "2020-07-30",
    "publisher": "Zenodo",
    "bestAccessRight": {"label": "OPEN"},
    "pids": [
        {"scheme": "handle", "value": "1/2"},
        {"scheme": "doi", "value": "10.1/x"},
    ],
    "subjects": [{"subject": {"scheme": "FOS", "value": "health"}}] * 2,
    "language": {"label": "English"},
    "instances": [{"urls": ["https://zenodo.org/1"]}],
    "indicators": {"citationImpact": {"citationCount": 3.0}},
}


def _response(total=1934, size=3):
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "header": {"numFound": total},
        "results": [RECORD] * size,
    }
    return response


@patch("tooluniverse.openaire_graph.requests.get")
def test_dataset_search_forwards_page_and_exposes_exact_navigation(mock_get):
    mock_get.return_value = _response()
    result = OpenAIREDatasetTool(_config()).run(
        {"keywords": "genomics cancer", "size": 3, "page": 2}
    )

    assert mock_get.call_args.kwargs["params"]["page"] == 2
    assert result["metadata"] == {
        "source": "OpenAIRE",
        "api": "https://api.openaire.eu/graph/v2/researchProducts",
        "page": 2,
        "size": 3,
        "returned": 3,
        "total_results": 1934,
        "total_results_is_exact": True,
        "has_more": True,
        "next_page": 3,
        "result_set_complete": False,
    }


@pytest.mark.parametrize(
    "arguments,message",
    [
        ({"size": 0}, "size"),
        ({"size": 101}, "size"),
        ({"page": 0}, "page"),
        ({"page": True}, "page"),
    ],
)
def test_invalid_paging_is_rejected_instead_of_clamped(arguments, message):
    result = OpenAIREDatasetTool(_config()).run({"keywords": "x", **arguments})
    assert result["status"] == "error"
    assert message in result["error"]["message"].lower()


@patch("tooluniverse.openaire_graph.requests.get")
def test_dataset_search_uses_the_graph_api_and_its_filters(mock_get):
    mock_get.return_value = _response(size=1)
    result = OpenAIREDatasetTool(_config()).run(
        {"keywords": "climate", "funder": "EC", "country": "DE", "size": 1}
    )

    assert mock_get.call_args.args == (
        "https://api.openaire.eu/graph/v2/researchProducts",
    )
    assert mock_get.call_args.kwargs["params"] == {
        "search": "climate",
        "type": "dataset",
        "page": 1,
        "pageSize": 1,
        "relProjectFundingShortName": "EC",
        "countryCode": "DE",
    }
    assert result["data"]["datasets"] == [
        {
            "title": "Dataset",
            "description": "About it",
            "creators": ["Doe, Jane"],
            "date": "2020-07-30",
            "publisher": "Zenodo",
            "access_rights": "Open Access",
            "doi": "10.1/x",
            "subjects": ["health"],
        }
    ]


@patch("tooluniverse.openaire_graph.requests.get")
def test_paging_stops_at_the_last_record_openaire_lists(mock_get):
    mock_get.return_value = _response(total=50_000, size=100)
    tool = OpenAIREDatasetTool(_config())
    last = tool.run({"keywords": "x", "size": 100, "page": 100})
    assert last["metadata"]["has_more"] is False
    assert tool.run({"keywords": "x", "size": 100, "page": 101})["status"] == "error"


@pytest.mark.parametrize(
    "kind, sent", [("datasets", "dataset"), ("software", "software")]
)
@patch("tooluniverse.openaire_graph.requests.get")
def test_product_search_also_uses_the_graph_api(mock_get, kind, sent):
    mock_get.return_value = _response(size=1)
    tool = OpenAIRETool({"name": "OpenAIRE_search_publications"})

    data = tool.run({"query": "climate", "type": kind, "max_results": 1})["data"]

    assert mock_get.call_args.kwargs["params"]["type"] == sent
    assert (data["total_results"], data["has_more"], data["next_page"]) == (
        1934,
        True,
        2,
    )
    row = data["results"][0]
    assert (row["title"], row["authors"], row["year"]) == (
        "Dataset",
        ["Doe, Jane"],
        2020,
    )
    assert (row["doi"], row["url"]) == ("10.1/x", "https://zenodo.org/1")
    assert (row["citation_count"], row["type"]) == (3, kind)
    assert (
        tool.run({"query": "x", "type": kind, "max_results": 101})["status"] == "error"
    )


@patch("tooluniverse.openaire_graph.requests.get")
def test_a_doi_held_by_an_instance_is_returned(mock_get):
    held = [{"alternateIdentifiers": [{"scheme": "doi", "value": "10.1/held"}]}]
    mock_get.return_value = _response(size=1)
    mock_get.return_value.json.return_value["results"] = [
        {**RECORD, "pids": None, "instances": held}
    ]
    result = OpenAIREDatasetTool(_config()).run({"keywords": "x", "country": "de"})
    assert result["data"]["datasets"][0]["doi"] == "10.1/held"
    # OpenAIRE matches country codes by case and answers "de" with no records.
    assert mock_get.call_args.kwargs["params"]["countryCode"] == "DE"


@patch("tooluniverse.openaire_graph.requests.get")
def test_the_reason_for_a_refused_search_is_passed_on(mock_get):
    mock_get.return_value = Mock(status_code=400)
    mock_get.return_value.json.return_value = {"message": "Mismatched parentheses"}
    result = OpenAIREDatasetTool(_config()).run({"keywords": "(x"})
    assert "Mismatched parentheses" in result["error"]["details"]
