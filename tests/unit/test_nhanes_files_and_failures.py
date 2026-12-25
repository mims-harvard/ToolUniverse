"""NHANES file addresses for every cycle, and what an unreachable CDC means.

Checked against wwwn.cdc.gov on 2026-12-24: /Nchs/Nhanes/<cycle>/DataFiles/
answers HTTP 200 with a "page not found" web page for every file; the files are
under /Nchs/Data/Nhanes/Public/<first year>/DataFiles/.
"""

from unittest.mock import patch

import pandas as pd
import pytest
import requests

from tooluniverse.nhanes_tool import NHANESTool

pytestmark = pytest.mark.unit

ROW = (
    "<tr><td>LBXGH</td><td>Glycohemoglobin (%)</td><td>GHB_J</td>"
    "<td>Glyco &amp; Hb</td><td>2017</td><td>2018</td><td>Laboratory</td>"
    "<td>None</td></tr>"
)


def _tool(endpoint):
    return NHANESTool({"name": "nhanes", "fields": {"endpoint": endpoint}})


def _reply(status, body=""):
    response = requests.Response()
    response.status_code = status
    response._content = body.encode()
    return response


def _search(answer, **arguments):
    with patch("tooluniverse.nhanes_tool.requests.get", side_effect=answer):
        return _tool("search").run({"year": "2017-2018", **arguments})


@pytest.mark.parametrize(
    "status, body, reason",
    [(503, "", "503"), (200, "<html>maintenance</html>", "no variable table")],
)
def test_an_unreachable_catalog_is_not_zero_matches(status, body, reason):
    result = _search(lambda *_, **__: _reply(status, body), search_term="diabetes")
    assert result["status"] == "error"
    assert reason in result["error"]


def test_a_partly_read_catalog_says_what_is_missing():
    def answer(url, **_kwargs):
        if "Component=Laboratory" in url:
            return _reply(200, ROW)
        raise requests.ConnectionError("refused")

    result = _search(answer, search_term="glyco & hb")
    assert result["data"]["total_count"] == 1
    assert result["data"]["result_set_complete"] is False
    assert len(result["metadata"]["not_searched"]) == 4


@pytest.mark.parametrize(
    "cycle, query",
    [
        ("2021-2023", "&Cycle=2021-2023"),
        ("2017-2020", "&Cycle=2017-2020"),
        ("2017-2018", "&CycleBeginYear=2017"),
    ],
)
def test_the_catalog_is_asked_in_the_way_it_lists_the_cycle(cycle, query):
    """CycleBeginYear=2021 gives a page without variables."""
    asked = []

    def answer(url, **_kwargs):
        asked.append(url)
        return _reply(200, ROW)

    _search(answer, search_term="glyco", year=cycle)
    assert len(asked) == 5
    assert all(url.endswith(query) for url in asked)
    info = _tool("dataset_info").run({"year": cycle})
    assert all(d["download_url"].endswith(query) for d in info["data"]["datasets"])


def test_a_download_url_is_where_the_file_is():
    result = _search(lambda *_, **__: _reply(200, ROW), search_term="glyco")
    assert result["data"]["datasets"][0]["download_url"] == (
        "https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2017/DataFiles/GHB_J.XPT"
    )


@pytest.mark.parametrize(
    "component, cycle, name, expected",
    [
        ("Demographics", "1999-2000", None, "1999/DataFiles/DEMO.XPT"),
        ("Demographics", "2001-2002", None, "2001/DataFiles/DEMO_B.XPT"),
        ("Demographics", "2009-2010", None, "2009/DataFiles/DEMO_F.XPT"),
        ("Demographics", "2017-2018", None, "2017/DataFiles/DEMO_J.XPT"),
        ("Demographics", "2017-2020", None, "2017/DataFiles/P_DEMO.XPT"),
        ("Laboratory", "2017-2020", "P_GHB", "2017/DataFiles/P_GHB.XPT"),
        ("Laboratory", "2021-2023", "GHB", "2021/DataFiles/GHB_L.XPT"),
        ("Dietary", "2001-2002", None, "2001/DataFiles/DRXTOT_B.XPT"),
    ],
)
def test_every_cycle_names_its_files(component, cycle, name, expected):
    seen = []

    def download(_self, url):
        seen.append(url)
        return pd.DataFrame({"SEQN": [1.0]})

    with patch.object(NHANESTool, "_download_xpt", download):
        result = _tool("download_and_parse").run(
            {"component": component, "cycle": cycle, "dataset_name": name}
        )
    assert result["status"] == "success"
    assert seen[0].endswith(expected)


def test_a_failed_age_filter_does_not_return_every_age():
    def download(_self, url):
        if "DEMO" in url:
            raise ValueError("HTTP 503")
        return pd.DataFrame({"SEQN": [1.0, 2.0], "LBXGH": [5.0, 6.0]})

    with patch.object(NHANESTool, "_download_xpt", download):
        result = _tool("download_and_parse").run(
            {
                "component": "Laboratory",
                "cycle": "2017-2018",
                "dataset_name": "GHB",
                "age_min": 60,
            }
        )
    assert result["status"] == "error"
    assert "DEMO_J" in result["error"]
