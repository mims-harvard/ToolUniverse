"""An openFDA search that matches nothing is an answer, not an API error."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse.base_rest_tool import BaseRESTTool
from tooluniverse.openfda_tool import (
    OpenFDADrugEventsTool,
    OpenFDASearchTool,
    _openfda_fields_searched,
)

pytestmark = pytest.mark.unit

CONFIGS = {
    tool["name"]: tool
    for tool in json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "src/tooluniverse/data/openfda_tools.json"
        ).read_text()
    )
}
NO_MATCH = {
    "status": "error",
    "error": "API error (HTTP 404): No matches found!",
    "url": "https://api.fda.gov/drug/shortages.json",
    "status_code": 404,
    "detail": '{ "error": { "code": "NOT_FOUND", "message": "No matches found!" } }',
}


FIELD_EXISTS = {"status": "success", "data": {"meta": {"results": {"total": 9}}}}


def _run(name, upstream, probe=FIELD_EXISTS, first=NO_MATCH, **arguments):
    """Run the tool with ``upstream`` as the answer, ``probe`` as every answer to
    the ``_exists_`` field check and ``first`` as the answer without the skip.
    Returns (result, probed fields)."""
    cls = (
        OpenFDADrugEventsTool
        if name == "OpenFDA_search_drug_events"
        else OpenFDASearchTool
    )
    tool = cls(CONFIGS[name])
    probed = []
    asked = []

    def answer(arguments):
        asked.append(arguments)
        search = str(arguments.get("search") or "")
        if len(asked) > 1 and search.startswith("_exists_:"):
            probed.append(search.split(":", 1)[1])
            return dict(probe)
        return dict(upstream if len(asked) == 1 else first)

    with patch.object(BaseRESTTool, "run", side_effect=answer):
        return tool.run(arguments or {"search": "generic_name:cisplatin"}), probed


def test_no_match_is_an_empty_success():
    result, _ = _run("OpenFDA_search_drug_shortages", NO_MATCH)
    assert result["status"] == "success"
    assert result["data"]["results"] == []
    assert result["data"]["meta"]["results"]["total"] == 0
    assert "no record" in result["metadata"]["note"]


def test_the_hint_of_the_label_search_is_kept():
    result, _ = _run("OpenFDA_search_drug_labels", NO_MATCH)
    assert "retry with the name as free text" in result["metadata"]["note"]


@pytest.mark.parametrize(
    "upstream",
    [
        {**NO_MATCH, "detail": "<html>Not Found</html>"},
        {**NO_MATCH, "status_code": 500},
        {"status": "success", "data": {"results": [1]}},
    ],
)
def test_anything_else_is_passed_on(upstream):
    assert _run("OpenFDA_search_drug_shortages", upstream)[0] == upstream


def test_a_field_the_endpoint_does_not_carry_is_not_an_absence_of_data():
    """A mistyped field name reads as "no such record" unless it is checked.

    openFDA answers "genericname:cisplatin" with the same 404 NOT_FOUND as a
    search that genuinely matched nothing, so without the check the caller is
    told openFDA holds no such record when the query was simply misspelt.
    """
    result, probed = _run(
        "OpenFDA_search_drug_shortages",
        NO_MATCH,
        probe=NO_MATCH,
        search="genericname:cisplatin",
    )
    assert probed == ["genericname"]
    assert result["status"] == "error"
    assert "'genericname'" in result["error"]
    assert result["retryable"] is False


def test_a_field_the_endpoint_carries_leaves_the_answer_alone():
    result, probed = _run("OpenFDA_search_drug_shortages", NO_MATCH)
    assert probed == ["generic_name"]
    assert result["status"] == "success"


def test_free_text_with_no_field_term_is_not_probed():
    result, probed = _run("OpenFDA_search_drug_labels", NO_MATCH, search="cisplatin")
    assert probed == []
    assert result["status"] == "success"


@pytest.mark.parametrize(
    "search,fields",
    [
        ("generic_name:cisplatin", ["generic_name"]),
        ("a:1+AND+b:2", ["a", "b"]),
        ("(a:1) OR (a:2)", ["a"]),
        ("-a:1 !b.c:2 NOT d:3", ["a", "b.c", "d"]),
        ("receivedate:[20040101+TO+20081231]", ["receivedate"]),
        ("cisplatin", []),
        ("generic-name:x", ["generic-name"]),
        ("openfda.brand_name.exact:X", ["openfda.brand_name.exact"]),
        # A colon inside a value does not make a field.
        ('a:"see note: keep http://x.y/z cold" AND b:1', ["a", "b"]),
        (r'a:"5\" x: y"', ["a"]),
        (r"a:(x note\: y)", ["a"]),
        ("a:[2020-01-01T00:00:00 TO 2021-01-01T00:00:00]", ["a"]),
        # In a test for presence the field is what follows.
        ("_exists_:a", ["a"]),
        ("b:1 AND _missing_:a.b", ["b", "a.b"]),
    ],
)
def test_which_field_names_a_search_asks_about(search, fields):
    assert _openfda_fields_searched(search) == fields


@pytest.mark.parametrize(
    "probe,search,named",
    [
        ({"status": "error", "status_code": 503}, "a:1", "a"),
        (FIELD_EXISTS, " ".join(f"f{i}:1" for i in range(7)), "f5, f6"),
    ],
)
def test_a_field_that_was_not_checked_is_named(probe, search, named):
    result, probed = _run("OpenFDA_search_drug_ndc", NO_MATCH, probe, search=search)
    assert len(probed) <= 5
    assert result["status"] == "success"
    assert f"has the field(s) {named};" in result["metadata"]["note"]


BOTH = pytest.mark.parametrize(
    "name", ["OpenFDA_search_drug_enforcement", "OpenFDA_search_drug_events"]
)


@BOTH
def test_a_page_past_the_last_match_is_not_an_absence(name):
    found = {"status": "success", "data": {"meta": {"results": {"total": 42}}}}
    result, _ = _run(name, NO_MATCH, first=found, search="serious:1", skip=100)
    assert result["metadata"]["total_results"] == 42
    assert result["data"]["meta"]["results"]["total"] == 42
    assert "skip=100 is past the last of the 42" in result["metadata"]["note"]

    down = {"status": "error", "error": "timeout"}
    assert _run(name, NO_MATCH, first=down, search="a:1", skip=9)[0] == down


@BOTH
def test_a_count_over_an_unknown_field_is_an_error(name):
    nothing = {
        **NO_MATCH,
        "detail": NO_MATCH["detail"].replace("No matches found!", "Nothing to count"),
    }
    result, probed = _run(name, nothing, NO_MATCH, search="a:1", count="nofield.exact")
    assert probed == ["nofield.exact"]
    assert result["status"] == "error" and "'nofield.exact'" in result["error"]

    result, _ = _run(name, nothing, search="a:1", count="state.exact")
    assert result["status"] == "success"
    assert "No record of this search has a value" in result["metadata"]["note"]


def test_the_event_search_checks_only_the_callers_own_fields():
    name = "OpenFDA_search_drug_events"
    result, probed = _run(name, NO_MATCH, drug_name="zzz", reaction="NAUSEA")
    assert probed == []
    assert result["status"] == "success"
    result, probed = _run(name, NO_MATCH, NO_MATCH, drug_name="x", search="serius:1")
    assert probed == ["serius"]
    assert result["status"] == "error"
    closed = {**NO_MATCH, "detail": "<html>Not Found</html>"}
    assert _run(name, closed, drug_name="x")[0] == closed


def test_every_raw_openfda_search_uses_it():
    """No openFDA search is left reading a no-match as an API error."""
    assert not [n for n, t in CONFIGS.items() if t["type"] == "BaseRESTTool"]


def test_no_description_recommends_a_field_openfda_does_not_have():
    """Each of these was shown as an example and answers 404 (2026-12-24)."""
    text = " ".join(
        t["parameter"]["properties"]["search"]["description"] for t in CONFIGS.values()
    )
    for dead in ("decision_date_year", "marketing_status:", "recall_status:Open'"):
        assert dead not in text
