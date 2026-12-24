"""An openFDA search that matches nothing is an answer, not an API error."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse.base_rest_tool import BaseRESTTool
from tooluniverse.openfda_tool import OpenFDASearchTool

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


def _run(name, upstream, probe=FIELD_EXISTS, search="generic_name:cisplatin"):
    """Run the tool with ``upstream`` as the answer and ``probe`` as every
    answer to the ``_exists_`` field check. Returns (result, probed fields)."""
    tool = OpenFDASearchTool(CONFIGS[name])
    probed = []

    def answer(arguments):
        asked = str(arguments.get("search") or "")
        if asked.startswith("_exists_:"):
            probed.append(asked.split(":", 1)[1])
            return dict(probe)
        return dict(upstream)

    with patch.object(BaseRESTTool, "run", side_effect=answer):
        return tool.run({"search": search}), probed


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
    assert "no record" not in result.get("metadata", {}).get("note", "")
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
        ("-a:1 b.c:2", ["a", "b.c"]),
        ("receivedate:[20040101+TO+20081231]", ["receivedate"]),
        ("cisplatin", []),
        ("_exists_:a", []),
        ("a:1 b:2 c:3 d:4", ["a", "b", "c"]),
    ],
)
def test_which_field_names_a_search_asks_about(search, fields):
    """Only the name in front of a colon is a field, and at most three."""
    tool = OpenFDASearchTool(CONFIGS["OpenFDA_search_drug_shortages"])
    assert tool._fields_searched(search) == fields


def test_an_unreadable_probe_leaves_the_answer_alone():
    """A probe that fails for its own reason says nothing about the field."""
    result, probed = _run(
        "OpenFDA_search_drug_shortages",
        NO_MATCH,
        probe={"status": "error", "error": "timeout", "status_code": 503},
    )
    assert probed == ["generic_name"]
    assert result["status"] == "success"


def test_every_raw_openfda_search_uses_it():
    """No openFDA search is left reading a no-match as an API error."""
    assert not [n for n, t in CONFIGS.items() if t["type"] == "BaseRESTTool"]
