"""KEGG records and DailyMed labels are sent once, and cuts are announced."""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.dailymed_tool import GetSPLBySetIDTool
from tooluniverse.kegg_ext_tool import KEGGExtTool

pytestmark = pytest.mark.unit


def _record(genes):
    lines = ["ENTRY       EC 1.1.1.1                Enzyme"]
    lines += ["NAME        alcohol dehydrogenase;", "            ADH"]
    for i in range(genes):
        head = "GENES       " if i == 0 else " " * 12
        lines.append(f"{head}ORG{i}: " + "124(ADH1A) 125(ADH1B) 126(ADH1C)")
    return "\n".join(lines + ["///", ""])


def _ask(text, **arguments):
    tool = KEGGExtTool({"name": "x", "fields": {"endpoint": "get_enzyme"}})
    response = MagicMock(status_code=200, text=text)
    with patch("tooluniverse.kegg_ext_tool.requests.get", return_value=response):
        return tool.run({"ec_number": "1.1.1.1", **arguments})


def test_a_record_comes_by_section_and_not_again_as_text():
    reply = _ask(_record(150))
    assert "raw_data" not in reply["data"]
    assert len(reply["data"]["raw_fields"]["GENES"]) == 150
    assert "raw_fields_cut" not in reply["data"]
    assert "include_raw" in reply["metadata"]["note"]


def test_a_long_section_of_a_large_record_is_cut_and_counted():
    data = _ask(_record(5000))["data"]
    assert len(data["raw_fields"]["GENES"]) == 100
    assert data["raw_fields_cut"] == {"GENES": {"lines": 5000, "shown": 100}}
    assert data["names"] == ["alcohol dehydrogenase", "ADH"]


def test_include_raw_gives_everything():
    text = _record(5000)
    data = _ask(text, include_raw=True)["data"]
    assert data["raw_data"] == text
    assert len(data["raw_fields"]["GENES"]) == 5000


def test_a_label_is_sent_once():
    label = "<document>one label</document>"
    response = MagicMock(status_code=200, text=label)
    with patch("tooluniverse.dailymed_tool.requests.get", return_value=response):
        reply = GetSPLBySetIDTool({"name": "x"}).run({"setid": "abc"})
    assert reply["xml"] == label
    assert reply["data"]["characters"] == len(label)
    assert str(reply).count("one label") == 1
