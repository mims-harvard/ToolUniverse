"""SIDER name lookups, and web pages served with HTTP 200 by three databases."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tooluniverse.sider_tool import SiderTool
from tooluniverse.simbad_tool import SIMBADTool
from tooluniverse.stitch_tool import STITCHTool

pytestmark = pytest.mark.unit

DOWN = "<!DOCTYPE html><html><body>The service is down</body></html>"
PAIN = (
    "<h3>Side effects:</h3>"
    '<li><a href="/se/C0000737/">Abdominal pain</a> (775 drugs)</li>'
    '<li><a href="/se/C0030193/">Pain</a> (663 drugs)</li>'
    '<li><a href="/se/C0030196/">Pain in extremity</a> (300 drugs)</li>'
)
INSULIN = (
    '<li><a href="/drugs/16132438/">Humalog</a></li>'
    '<li><a href="/drugs/16129672/">Insulin</a></li>'
)


def _http(text, status=200):
    return SimpleNamespace(
        status_code=status, text=text, raise_for_status=lambda: None, url="u"
    )


def _sider(operation, search_page, seen):
    tool = SiderTool({"fields": {"operation": operation}})

    def get(url, timeout=None):
        seen.append(url.split("embl.de")[1])
        if "searchBox" in url:
            return _http(search_page)
        return _http('<h1>Page</h1><li><a href="/drugs/1/">x</a></li>')

    tool.session.get = get
    return tool


def test_the_side_effect_with_exactly_that_name_is_used():
    seen = []
    tool = _sider("get_drugs_for_side_effect", PAIN, seen)
    data = tool.run({"side_effect_name": "pain"})["data"]
    assert seen[-1] == "/se/C0030193/"
    assert data["meddra_code"] == "C0030193"
    assert "name_match" not in data


def test_without_an_exact_name_the_choice_is_disclosed():
    seen = []
    tool = _sider("get_drugs_for_side_effect", PAIN, seen)
    match = tool.run({"side_effect_name": "pai"})["data"]["name_match"]
    assert seen[-1] == "/se/C0000737/"
    assert match["used"] == "Abdominal pain"
    assert match["other_matches"] == ["Pain", "Pain in extremity"]


@pytest.mark.parametrize("operation", ["get_side_effects", "get_indications"])
def test_the_drug_with_exactly_that_name_is_used(operation):
    seen = []
    _sider(operation, INSULIN, seen).run({"drug_name": "insulin"})
    assert seen[-1] == "/drugs/16129672/"


@pytest.mark.parametrize(
    "operation, arguments",
    [
        ("search_drug", {"drug_name": "aspirin"}),
        ("search_side_effect", {"side_effect_name": "headache"}),
        ("get_side_effects", {"sider_drug_id": "2244"}),
        ("get_indications", {"sider_drug_id": "2244"}),
        ("get_drugs_for_side_effect", {"meddra_code": "C0018681"}),
    ],
)
def test_sider_page_of_another_kind_is_an_error(operation, arguments):
    tool = SiderTool({"fields": {"operation": operation}})
    tool.session.get = lambda url, timeout=None: _http(DOWN)
    answer = tool.run(arguments)
    assert answer["status"] == "error"
    assert answer["retryable"] is True


@pytest.mark.parametrize(
    "operation", ["get_chemical_protein_interactions", "get_interaction_partners"]
)
def test_stitch_web_page_is_an_error(operation):
    tool = STITCHTool({"fields": {"operation": operation}})
    with patch("tooluniverse.stitch_tool.requests.get", return_value=_http(DOWN)):
        if operation == "get_interaction_partners":
            answer = tool._get_interactors({"identifiers": ["TP53"]})
        else:
            answer = tool._get_interactions({"identifiers": ["aspirin"]})
    assert answer["status"] == "error"
    assert "web page" in answer["error"]


def test_simbad_web_page_moves_on_to_the_next_mirror():
    pages = [_http(DOWN), _http("M  31 | 00 42 44.330 +41 16 07.50 | Galaxy")]
    with patch("tooluniverse.simbad_tool.requests.post", side_effect=pages):
        answer = SIMBADTool({"name": "x"}).run({"object_name": "M31"})
    assert answer["data"]["count"] == 1
    assert answer["metadata"]["answered_by"] == "simbad.idia.ac.za"


def test_simbad_web_pages_everywhere_is_an_error():
    with patch("tooluniverse.simbad_tool.requests.post", return_value=_http(DOWN)):
        answer = SIMBADTool({"name": "x"}).run({"object_name": "M31"})
    assert answer["status"] == "error"
