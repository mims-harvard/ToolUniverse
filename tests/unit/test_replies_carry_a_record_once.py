"""A DailyMed label is sent once; a KEGG record is sent once with compact=true."""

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


def test_a_record_is_complete_unless_compact_is_asked_for():
    text = _record(5000)
    reply = _ask(text)
    assert reply["data"]["raw_data"] == text
    assert len(reply["data"]["raw_fields"]["GENES"]) == 5000
    assert "raw_fields_cut" not in reply["data"]
    # Named before the record, where a reply cut at the end still shows it.
    assert "compact=true" in reply["metadata"]["note"]
    assert list(reply) == ["status", "metadata", "data"]


def test_an_ordinary_record_has_no_note():
    assert "note" not in _ask(_record(150))["metadata"]


def test_compact_leaves_out_the_text():
    reply = _ask(_record(150), compact=True)
    assert "raw_data" not in reply["data"]
    assert len(reply["data"]["raw_fields"]["GENES"]) == 150
    assert "raw_fields_cut" not in reply["data"]
    assert "raw_data" in reply["metadata"]["note"]


def test_compact_cuts_and_counts_a_long_section_of_a_large_record():
    reply = _ask(_record(5000), compact=True)
    data = reply["data"]
    assert len(data["raw_fields"]["GENES"]) == 100
    assert data["raw_fields_cut"] == {"GENES": {"lines": 5000, "shown": 100}}
    assert "GENES" in reply["metadata"]["note"]
    assert data["names"] == ["alcohol dehydrogenase", "ADH"]


def test_an_error_is_the_same_with_compact():
    assert _ask("", compact=True) == _ask("")
    assert _ask("")["status"] == "error"


def test_a_label_is_sent_once():
    label = '<document xmlns="urn:hl7-org:v3">one label</document>'
    response = MagicMock(status_code=200, text=label, headers={})
    with patch("tooluniverse.dailymed_tool.requests.get", return_value=response):
        reply = GetSPLBySetIDTool({"name": "x"}).run({"setid": "abc"})
    assert reply["xml"] == label
    assert reply["data"]["characters"] == len(label)
    assert str(reply).count("one label") == 1
