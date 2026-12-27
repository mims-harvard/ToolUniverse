"""A web page, an unknown name or an ignored filter is not "nothing found".

Answers below are the ones the services gave on 2026-12-24.
"""

import json
from unittest.mock import patch

import pytest
import requests

from tooluniverse.archs4_tool import ARCHS4Tool
from tooluniverse.isrctn_tool import ISRCTNGetTrialTool, ISRCTNSearchTool
from tooluniverse.pathwaycommons_tool import PathwayCommonsTool
from tooluniverse.re3data_tool import Re3DataTool

pytestmark = pytest.mark.unit

PAGE = "<html><head><title>maintenance</title></head><body>x</body></html>"


def _reply(body, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    response.headers["content-type"] = "text/html"
    return response


def _archs4(operation, body, **arguments):
    tool = ARCHS4Tool({"name": "a", "fields": {"operation": operation}})
    calls = []

    def answer(_url, **kwargs):
        calls.append(kwargs.get("json"))
        return _reply(body(kwargs) if callable(body) else body)

    tool.session.get = tool.session.post = answer
    return tool.run(arguments), calls


@pytest.mark.parametrize(
    "body",
    [PAGE, "id,min,q1,median,q3,max,color\nSystem,,,,,,\nSystem.Bone,,,,,,\n"],
    ids=["web page", "unknown gene"],
)
def test_archs4_without_values_is_not_zero_expression(body):
    result, _ = _archs4("get_gene_expression", body, gene="NOTAGENE")
    assert result["status"] == "error"


def test_archs4_finds_a_lower_case_symbol():
    def answer(kwargs):
        if kwargs["json"]["id"] == "tp53":
            return {"error": "tp53 not in colids"}
        return {"rowids": ["TP53", "PTBP1"], "values": [1.0, 0.48]}

    result, calls = _archs4("get_gene_correlations", answer, gene="tp53")
    assert [c["gene"] for c in result["data"]] == ["PTBP1"]
    assert calls[1]["id"] == "TP53"


def test_archs4_unknown_gene_has_no_correlations_and_says_so():
    result, _ = _archs4(
        "get_gene_correlations",
        {"error": "NOTAGENE not in colids"},
        gene="NOTAGENE",
    )
    assert result["status"] == "error"
    assert "not in colids" in result["error"]


@pytest.mark.parametrize(
    "tool, arguments",
    [
        (ISRCTNSearchTool, {"query": "asthma"}),
        (ISRCTNGetTrialTool, {"isrctn_id": "ISRCTN12336055"}),
    ],
)
def test_isrctn_web_page_is_not_an_empty_registry(tool, arguments):
    with patch("tooluniverse.isrctn_tool.requests.get", return_value=_reply(PAGE)):
        result = tool({"name": "ISRCTN", "fields": {}}).run(arguments)
    assert result["status"] == "error"


def _pathway_commons(operation, body, **arguments):
    tool = PathwayCommonsTool({"name": "p", "fields": {"operation": operation}})
    tool.session.get = lambda *_, **__: _reply(body)
    return tool.run(arguments)


def test_pathway_commons_web_page_is_not_an_absent_path():
    result = _pathway_commons("paths_between", PAGE, genes=["BRCA1", "BRCA2"])
    assert result["status"] == "error"


def test_pathway_commons_unknown_uri_is_an_error():
    body = {"propertyPath": "Pathway/displayName", "traverseEntry": [], "empty": True}
    result = _pathway_commons("get_pathway", body, uri="http://foo/bar")
    assert result["status"] == "error"
    assert "no pathway" in result["error"]


def test_pathway_commons_failed_requests_do_not_make_a_uri_unknown():
    tool = PathwayCommonsTool({"name": "p", "fields": {"operation": "get_pathway"}})
    # The name is absent, and every other request fails.
    tool._traverse = lambda _uri, path: [] if path.endswith("displayName") else None
    result = tool.run({"uri": "http://foo/bar"})
    assert "no pathway" not in str(result.get("error"))


def _re3data(body, **arguments):
    calls = []

    def send(_session, _method, _url, params=None, **_kwargs):
        calls.append(params)
        return _reply(body)

    with patch("tooluniverse.re3data_tool.request_with_retry", send):
        tool = Re3DataTool({"name": "re3data_search_repositories"})
        return tool.run({"query": "genomics", **arguments}), calls


LIST = (
    "<list><repository><id>r3d1</id><doi>x</doi><name>Array Express</name>"
    "</repository></list>"
)


def test_re3data_filters_by_subject_and_country():
    # The subject used to be looked for in the repository's name, and the
    # country was dropped.
    result, calls = _re3data(LIST, subjects="medicine", countries="gbr")
    assert calls[0]["subjects[]"] == "22 Medicine"
    assert calls[0]["countries[]"] == "GBR"
    assert result["count"] == 1


@pytest.mark.parametrize("filters", [{"subjects": "wizardry"}, {"countries": "UK"}])
def test_re3data_refuses_a_filter_it_cannot_apply(filters):
    result, calls = _re3data(LIST, **filters)
    assert result["status"] == "error"
    assert not calls


@pytest.mark.parametrize("known", [True, False])
def test_re3data_unknown_code_is_told_from_no_match(known):
    def send(_session, _method, _url, params=None, **_kwargs):
        return _reply(LIST if known and not params["query"] else "<list></list>")

    with patch("tooluniverse.re3data_tool.request_with_retry", send):
        tool = Re3DataTool({"name": "re3data_search_repositories"})
        result = tool.run({"query": "genomics", "countries": "ZZZ"})
    assert result["status"] == ("success" if known else "error")


def test_re3data_web_page_is_not_an_empty_registry():
    result, _ = _re3data(PAGE)
    assert result["status"] == "error"
