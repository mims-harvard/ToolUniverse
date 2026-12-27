"""A brand name a database does not file under must not read as 'nothing known'."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

import tooluniverse.generic_drug_name as generic
from tooluniverse.tool_registry import get_tool_class_lazy

pytestmark = pytest.mark.unit
DATA = Path(__file__).parents[2] / "src/tooluniverse/data"
TOOLS = [
    tool
    for path in DATA.glob("*_tools.json")
    for tool in json.loads(path.read_text(encoding="utf-8"))
    if isinstance(tool, dict) and (tool.get("fields") or {}).get("drug_name_params")
]


class _Source:
    """A database that files clopidogrel under that name only."""

    tool_config = {"fields": {"drug_name_params": ["drug", "drug_name"]}}

    def __init__(self, empty=None):
        self.asked = []
        self.empty = {"status": "success", "data": []} if empty is None else empty

    @generic.retry_with_generic_name
    def run(self, arguments):
        value = arguments.get("drug") or arguments.get("drug_name")
        self.asked.append(value)
        if value in ("clopidogrel", ["clopidogrel"]):
            return {"status": "success", "data": [{"gene": "CYP2C19"}]}
        return self.empty


def _names(*names):
    return patch.object(generic, "ingredient_names", return_value=list(names))


@pytest.mark.parametrize(
    "empty",
    [
        {"status": "success", "data": []},
        {"status": "success", "data": {"results": [], "count": 0}},
        {"status": "success", "data": {"drugs": {"nodes": []}}},
        {"status": "error", "error": "No CPIC guideline found for drug 'Plavix'."},
        {"status": "error", "error": "Drug not found in FDA approvals database"},
    ],
)
def test_an_empty_answer_is_asked_again_by_generic_name(empty):
    """The answer says which name it is for."""
    source = _Source(empty)
    with _names("clopidogrel"):
        result = source.run({"drug_name": "Plavix"})
    assert source.asked == ["Plavix", "clopidogrel"]
    assert result["data"] == [{"gene": "CYP2C19"}]
    assert result["name_resolution"]["asked_for"] == "Plavix"
    assert result["name_resolution"]["searched_for"] == "clopidogrel"


NOT_FOUND = {"status": "error", "error": "No CPIC guideline found for 'Coumadin'."}


@pytest.mark.parametrize(
    "second",
    [
        # What CPIC answers for warfarin: a guideline without a table, and why.
        {"status": "success", "data": {"recommendations": [], "note": "algorithm"}},
        # And for erythromycin: a known drug without a guideline.
        {"status": "error", "error": "CPIC lists 'warfarin' but has no guideline"},
        {"status": "error", "error": "CPIC API error: timeout"},
    ],
)
def test_what_is_said_about_the_generic_name_is_passed_on(second):
    """'No guideline found' would be wrong once the drug is known, or unanswered."""

    class Source:
        tool_config = _Source.tool_config

        @generic.retry_with_generic_name
        def run(self, arguments):
            return second if arguments["drug"] == "warfarin" else NOT_FOUND

    with _names("warfarin"):
        result = Source().run({"drug": "Coumadin"})
    assert {k: v for k, v in result.items() if k != "name_resolution"} == second
    assert result["name_resolution"]["searched_for"] == "warfarin"


def test_a_list_of_one_name_stays_a_list():
    """DGIdb takes a list."""
    source = _Source()
    with _names("clopidogrel"):
        source.run({"drug": ["Plavix"]})
    assert source.asked == [["Plavix"], ["clopidogrel"]]


@pytest.mark.parametrize(
    "names", [(), ("sulfamethoxazole", "trimethoprim"), ("plavix",), ("other",)]
)
def test_otherwise_the_first_answer_stands(names):
    """Unknown names, combinations, the same name, and a generic also missing."""
    source = _Source()
    with _names(*names):
        assert source.run({"drug": "Plavix"}) == source.empty


@pytest.mark.parametrize(
    "answer",
    [
        {"status": "success", "data": [{"x": 1}]},
        {"status": "error", "error": "CPIC API error: timeout"},
    ],
)
def test_an_answer_or_a_failure_costs_no_lookup(answer):
    """RxNorm is only asked when the database had nothing."""
    with _names("clopidogrel") as lookup:
        assert _Source(answer).run({"drug": "Plavix"}) == answer
    lookup.assert_not_called()


def test_rxnorm_being_down_changes_nothing():
    """The empty answer is still an answer."""
    source = _Source()
    with patch.object(
        generic, "ingredient_names", side_effect=requests.ConnectionError
    ):
        assert source.run({"drug": "Plavix"}) == source.empty


def test_past_the_last_page_no_other_name_is_searched():
    """The name is listed; only this page of it is empty."""

    class Source:
        tool_config = _Source.tool_config

        @generic.retry_with_generic_name
        def run(self, arguments):
            rows = [] if arguments["offset"] else [{"x": 1}]
            return {"status": "success", "data": rows}

    with _names("acetaminophen") as lookup:
        assert Source().run({"drug": "Tylenol", "offset": 50})["data"] == []
    lookup.assert_not_called()


def test_a_later_page_of_the_generic_name_is_reached():
    """The caller follows next_offset with the name it first asked for."""
    source = _Source()
    with _names("clopidogrel"):
        result = source.run({"drug": "Plavix", "offset": 5})
    assert source.asked == ["Plavix", "Plavix", "clopidogrel"]
    assert result["data"] == [{"gene": "CYP2C19"}]


def _rxnorm(rxcui, **related):
    """RxNorm's two replies: the id of a name, and what is related to it."""
    groups = [
        {"tty": tty, "conceptProperties": [{"rxcui": i, "name": n} for i, n in rows]}
        for tty, rows in related.items()
    ]
    replies = [
        {"idGroup": {"rxnormId": [rxcui]} if rxcui else {}},
        {"relatedGroup": {"conceptGroup": groups}},
    ]
    responses = [MagicMock(json=MagicMock(return_value=reply)) for reply in replies]
    return patch.object(generic, "request_with_retry", side_effect=responses)


TRASTUZUMAB = [("224905", "trastuzumab")]


@pytest.mark.parametrize(
    "rxcui, related, expected",
    [
        ("174742", {"IN": [("32968", "clopidogrel")]}, ["clopidogrel"]),
        # A salt is the same drug.
        (
            "2556",
            {"IN": [("1", "citalopram")], "PIN": [("2", "citalopram hydrobromide")]},
            ["citalopram"],
        ),
        # Kadcyla and Enhertu are not Herceptin.
        (
            "1371046",
            {"IN": TRASTUZUMAB, "PIN": [("1371041", "ado-trastuzumab emtansine")]},
            ["trastuzumab emtansine"],
        ),
        (
            "2267577",
            {"IN": TRASTUZUMAB, "PIN": [("3", "fam-trastuzumab deruxtecan-nxki")]},
            ["trastuzumab deruxtecan"],
        ),
        # Lutathera is not the peptide without its isotope.
        (
            "4",
            {"IN": [("5", "dotatate")], "PIN": [("6", "lutetium Lu 177 dotatate")]},
            ["lutetium Lu 177 dotatate"],
        ),
        # A biosimilar keeps the name of the drug it copies.
        ("7", {"IN": TRASTUZUMAB, "PIN": [("8", "trastuzumab-anns")]}, ["trastuzumab"]),
        # Asked for the antibody itself, its conjugates are listed as well.
        (
            "224905",
            {"IN": TRASTUZUMAB, "PIN": [("1371041", "ado-trastuzumab emtansine")]},
            ["trastuzumab"],
        ),
        (None, {}, []),
    ],
)
def test_the_name_searched_is_the_same_drug(rxcui, related, expected):
    """Replies as rxnav.nlm.nih.gov gives them (shortened)."""
    with _rxnorm(rxcui, **related):
        assert generic.ingredient_names("name") == expected


@pytest.mark.parametrize("tool", TOOLS, ids=lambda tool: tool["name"])
def test_every_tool_that_lists_drug_names_uses_the_retry(tool):
    """The config key does nothing unless run() is decorated."""
    assert set(tool["fields"]["drug_name_params"]) <= set(
        tool["parameter"]["properties"]
    )
    assert hasattr(get_tool_class_lazy(tool["type"]).run, "__wrapped__")


def test_the_tools_are_listed():
    """Guards the parametrised test above against finding nothing."""
    assert len(TOOLS) == 17
