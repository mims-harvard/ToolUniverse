"""A page past the last openFDA record is not "no match".

openFDA answers both with the same HTTP 404 (recorded in NO_MATCH below), so
these tools reported 0 matches, advised on the spelling of a correct name, or
went on to a looser search and returned records of that one instead.
"""

import importlib
import json
import sys
import types
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

import tooluniverse

pytestmark = pytest.mark.unit

DATA = Path(tooluniverse.__file__).parent / "data"
MAX_SKIP = 25000
DRUG_NAMES = "tooluniverse.data.fda_drugs_with_brand_generic_names_for_tool"
NO_MATCH = {"error": {"code": "NOT_FOUND", "message": "No matches found!"}}
TOO_FAR = {
    "error": {"code": "BAD_REQUEST", "message": "Skip value must 25000 or less."}
}
CLASSES = {
    "FDALabelTool": "fda_label_tool",
    "FDAOrangeBookTool": "fda_orange_book_tool",
    "OpenFDAApprovalTool": "openfda_approval_tool",
    "FDADrugAdverseEventDetailTool": "openfda_adv_tool",
    "FDADrugInteractionDetailTool": "openfda_adv_tool",
    "FDADrugLabel": "openfda_tool",
    "FDADrugLabelFieldValueTool": "openfda_tool",
}
FILES = {
    "FDA_search_drug_labels": "openfda_label_tools",
    "FDA_OrangeBook_search_drug": "fda_orange_book_tools",
    "OpenFDA_search_drug_approvals": "openfda_approval_tools",
    "FAERS_": "fda_drug_adverse_event_detail_tools",
    "FDA_get_": "fda_drug_labeling_tools",
}
WARFARIN = {"medicinalproduct": "WARFARIN"}
# tool, arguments, the paging argument
TOOLS = [
    ("FDA_search_drug_labels", {"drug_name": "sodium chloride"}, "offset"),
    ("FDA_search_drug_labels", {"indication": "hypertension"}, "offset"),
    ("FDA_OrangeBook_search_drug", {"generic_name": "ibuprofen"}, "offset"),
    ("OpenFDA_search_drug_approvals", {"drug_name": "ibuprofen"}, "offset"),
    ("FAERS_search_adverse_event_reports", WARFARIN, "skip"),
    (
        "FAERS_search_reports_by_drug_and_reaction",
        {**WARFARIN, "reactionmeddrapt": "HAEMORRHAGE"},
        "skip",
    ),
    ("FAERS_search_serious_reports_by_drug", WARFARIN, "skip"),
    (
        "FAERS_search_reports_by_drug_and_indication",
        {**WARFARIN, "drugindication": "ATRIAL FIBRILLATION"},
        "skip",
    ),
    (
        "FAERS_search_reports_by_drug_and_outcome",
        {**WARFARIN, "reactionoutcome": "Fatal"},
        "skip",
    ),
    (
        "FAERS_search_reports_by_drug_combination",
        {"medicinalproducts": ["IBUPROFEN", "WARFARIN"]},
        "skip",
    ),
    (
        "FDA_get_dosage_and_storage_information_by_drug_name",
        {"drug_name": "ibuprofen"},
        "skip",
    ),
    (
        "FDA_get_drug_names_by_indication",
        {"indication": "high blood pressure"},
        "skip",
    ),
    (
        "FDA_get_drug_label_info_by_field_value",
        {
            "field": "openfda.generic_name",
            "field_value": "ibuprofen",
            "return_fields": ["openfda.generic_name"],
        },
        "skip",
    ),
]
# #1342 wraps the run of these two tools in retry_with_generic_name. Before it
# looks a brand name up, an answer with nothing in it is asked again from the
# first record -- the same search, as the check below -- so a page past the end
# costs one request more for them than the rule in openfda_paging does by itself.
ASKS_AGAIN_FROM_THE_FIRST_RECORD = {
    "FDA_OrangeBook_search_drug",
    "OpenFDA_search_drug_approvals",
}
EVERY_TOOL = pytest.mark.parametrize(
    "name, arguments, paging", TOOLS, ids=[f"{t[0]}-{list(t[1])[0]}" for t in TOOLS]
)


def _config(name):
    stem = next(f for prefix, f in FILES.items() if name.startswith(prefix))
    configs = json.loads((DATA / f"{stem}.json").read_text(encoding="utf-8"))
    return next(c for c in configs if c["name"] == name)


def _response(body, status=200):
    response = requests.Response()
    response.status_code = status
    response.url = "https://api.fda.gov/test"
    response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return response


def _row(number):
    name = {"brand_name": ["ADVIL"], "generic_name": ["IBUPROFEN"]}
    return {
        "id": f"id-{number}",
        "set_id": f"set-{number}",
        "application_number": f"ANDA{number}",
        "safetyreportid": str(number),
        "openfda": name,
        "indications_and_usage": [f"text {number}"],
        "dosage_and_administration": [f"text {number}"],
        "storage_and_handling": [f"text {number}"],
    }


class FakeOpenFDA:
    """openFDA's answers by search: a number of matches, or rows."""

    def __init__(self, matches, first_page=None):
        self.matches = matches
        self.first_page = first_page  # what a check from the first record gets
        self.asked = []

    def __call__(self, url, params=None, **_):
        if params is None:
            query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        else:
            query = params
        search = query["search"]
        limit, skip = int(query["limit"]), int(query.get("skip") or 0)
        self.asked.append((search, limit, skip))
        if self.first_page is not None and len(self.asked) > 1:
            if isinstance(self.first_page, Exception):
                raise self.first_page
            return self.first_page
        if skip > MAX_SKIP:
            return _response(TOO_FAR, 400)
        rows = self.matches(search)
        rows = range(rows) if isinstance(rows, int) else rows
        page = rows[skip : skip + limit]
        if not page:
            return _response(NO_MATCH, 404)
        meta = {"skip": skip, "limit": limit, "total": len(rows)}
        return _response(
            {
                "meta": {"results": meta},
                "results": [_row(r) if isinstance(r, int) else r for r in page],
            }
        )


def _run(name, arguments, fake):
    config = _config(name)
    module = importlib.import_module(f"tooluniverse.{CLASSES[config['type']]}")
    cls = next(
        c
        for c in vars(module).values()
        if isinstance(c, type)
        and c.__name__ in (config["type"], config["type"] + "Tool")
    )
    # The real table has 77,000 lines and takes over a minute to import under
    # coverage; it only offers close spellings, which these tests do not use.
    names = types.ModuleType(DRUG_NAMES)
    names.drug_list = []
    with (
        patch.dict(sys.modules, {DRUG_NAMES: names}),
        patch("requests.get", fake),
        patch("time.sleep"),
    ):
        return cls(config).run(dict(arguments))


def _page(result):
    """(rows, total) from any of these tools' answers."""
    data = result.get("data")
    for rows in (
        result.get("reports"),
        result.get("results"),
        data if isinstance(data, list) else None,
        (data or {}).get("drugs") if isinstance(data, dict) else None,
        (data or {}).get("approvals") if isinstance(data, dict) else None,
    ):
        if rows is not None:
            break
    meta = result.get("metadata") or result.get("meta") or {}
    for source in (result, data if isinstance(data, dict) else {}, meta):
        for key in ("total_available", "total"):
            if key in source:
                return rows, source[key]
    raise AssertionError(f"no total in {result}")


def _first_search_only(total, wider=900):
    """``total`` matches for the first search asked, ``wider`` for any other."""
    first = []

    def matches(search):
        first.append(search)
        return total if search == first[0] else wider

    return matches


@EVERY_TOOL
@pytest.mark.parametrize("beyond", [0, 7])
def test_a_page_past_the_end_keeps_the_total(name, arguments, paging, beyond):
    fake = FakeOpenFDA(_first_search_only(12))
    result = _run(name, {**arguments, paging: 12 + beyond, "limit": 5}, fake)

    assert _page(result) == ([], 12)
    assert result.get("status", "success") == "success"
    assert "error" not in result
    text = json.dumps(result)
    assert f"{paging}={12 + beyond} is past the last of the 12 matching" in text
    assert "spelling" not in text.lower().replace("british spelling", "")
    assert "suggestion" not in result
    # The same search once more from its first record, and no other search.
    search = fake.asked[0][0]
    expected = [(search, 5, 12 + beyond), (search, 1, 0)]
    if name in ASKS_AGAIN_FROM_THE_FIRST_RECORD:
        expected.append((search, 5, 0))
    assert fake.asked == expected


@EVERY_TOOL
def test_a_page_with_records_is_asked_for_once(name, arguments, paging):
    fake = FakeOpenFDA(_first_search_only(12))
    result = _run(name, {**arguments, paging: 10, "limit": 5}, fake)

    rows, total = _page(result)
    assert (len(rows), total, len(fake.asked)) == (2, 12, 1)
    assert "is past the last" not in json.dumps(result)


@EVERY_TOOL
def test_a_search_without_matches_answers_as_on_the_first_page(name, arguments, paging):
    answers = [
        _run(name, {**arguments, paging: at, "limit": 5}, FakeOpenFDA(lambda _: 0))
        for at in (0, 40)
    ]
    assert _page(answers[0]) == _page(answers[1]) == ([], 0)
    for key in ("status", "error", "suggestion", "note"):
        assert answers[0].get(key) == answers[1].get(key)
    assert "is past the last" not in json.dumps(answers[1])


FAILURES = {
    "closed endpoint": _response(b"<html>Not Found</html>", 404),
    "too many requests": _response(
        {"error": {"code": "OVER_RATE_LIMIT", "message": "too many"}}, 429
    ),
    "server error": _response(
        {"error": {"code": "SERVER_ERROR", "message": "down"}}, 500
    ),
    "time-out": requests.exceptions.ReadTimeout("timed out"),
    "no total": _response({"meta": {}, "results": [_row(1)]}),
}


@EVERY_TOOL
@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
def test_a_failed_check_is_an_error(name, arguments, paging, failure):
    fake = FakeOpenFDA(_first_search_only(12), first_page=failure)
    result = _run(name, {**arguments, paging: 40, "limit": 5}, fake)

    assert result["status"] == "error"
    assert "No matches found" not in json.dumps(result)
    assert "spelling" not in json.dumps(result).lower()
    assert len({search for search, _, _ in fake.asked}) == 1


@EVERY_TOOL
def test_a_closed_endpoint_is_an_error(name, arguments, paging):
    closed = FAILURES["closed endpoint"]
    result = _run(name, arguments, lambda *_, **__: closed)
    assert result["status"] == "error"


@pytest.mark.parametrize("at, total", [(3, 3), (1, 3)])
def test_a_label_fallback_stops_at_its_own_last_page(at, total):
    """Page 1 came from the term search (3 labels), so later pages do too."""

    def matches(search):
        if 'indications_and_usage:"high blood pressure"' in search:
            return 0
        return 900 if "clinical_studies" in search else total

    arguments = {"indication": "high blood pressure", "limit": 1}
    name = "FDA_get_drug_names_by_indication"
    result = _run(name, {**arguments, "skip": at}, FakeOpenFDA(matches))

    rows, found = _page(result)
    assert (len(rows), found) == (1 if at < total else 0, total)
    assert "No exact phrase match" in result["note"]
    assert ("is past the last of the 3" in result["note"]) == (at >= total)


def _other_product(number):
    """A label that only lists aspirin among the ingredients of another drug."""
    return {
        **_row(number),
        "openfda": {"brand_name": ["OTHER"], "generic_name": ["OTHER"]},
        "spl_product_data_elements": ["OTHER other ASPIRIN"],
    }


@pytest.mark.parametrize("own", [False, True])
def test_a_first_page_of_other_products_leaves_paging_to_the_next_search(own):
    """The name search finds 30 labels of other products; page 1 drops them all."""
    aspirin = {
        **_row(0),
        "openfda": {"brand_name": ["ASPIRIN"], "generic_name": ["ASPIRIN"]},
    }
    named = [_other_product(n) for n in range(30)]
    if own:
        named[4] = aspirin  # now page 1 has a label of its own to show

    def matches(search):
        return named if 'openfda.brand_name:"aspirin"' in search else [aspirin] * 60

    name = "FDA_get_dosage_and_storage_information_by_drug_name"
    arguments = {"drug_name": "aspirin", "limit": 25, "skip": 40}
    result = _run(name, arguments, FakeOpenFDA(matches))

    rows, total = _page(result)
    assert (bool(rows), total) == ((False, 30) if own else (True, 60))


def test_a_label_shortened_name_and_its_route_keep_the_total():
    names = {"brand_name": ["CALAN"], "generic_name": ["VERAPAMIL"]}
    labels = [{**_row(n), "openfda": names} for n in range(4)]

    def matches(search):
        return labels if 'openfda.brand_name:"verapamil"' in search else 0

    arguments = {"drug_name": "verapamil SR", "route": "ORAL", "limit": 2, "skip": 9}
    name = "FDA_get_dosage_and_storage_information_by_drug_name"
    result = _run(name, arguments, FakeOpenFDA(matches))

    assert _page(result) == ([], 4)
    assert result["name_searched_as"] == "verapamil"
    assert result["route_applied"] == "ORAL"
    assert "skip=9 is past the last of the 4 matching labels" in result["note"]


def test_a_section_no_label_has_is_not_explained_as_a_spelling_error():
    """The drug has 3 labels, none with the section, and the page is past them."""

    def matches(search):
        return 0 if "_exists_:pharmacogenomics" in search else 3

    name = "FDA_get_pharmacogenomics_info_by_drug_name"
    arguments = {"drug_name": "ibuprofen", "limit": 5, "skip": 9}
    result = _run(name, arguments, FakeOpenFDA(matches))

    assert result["error"]["code"] == "NOT_FOUND"
    assert "it matches 3 openFDA label(s)" in result["suggestion"]
    assert "checking spelling" not in result["suggestion"]


def test_unlinked_labels_keep_their_total_past_the_end():
    """These are filtered and paged here, so the end is found here too."""
    unlinked = [
        {"id": str(n), "spl_product_data_elements": [f"OSIMERTINIB osimertinib {n}"]}
        for n in range(5)
    ]

    def matches(search):
        return unlinked if search.startswith("spl_product_data_elements") else 0

    arguments = {"drug_name": "osimertinib", "offset": 5}
    result = _run("FDA_search_drug_labels", arguments, FakeOpenFDA(matches))

    assert _page(result) == ([], 5)
    assert "past the last of the 5" in result["metadata"]["past_end_note"]
    assert "suggestion" not in result


@pytest.mark.parametrize(
    "name, arguments, paging", [t for t in TOOLS if t[0].startswith(("FAERS", "Open"))]
)
def test_an_offset_openfda_refuses_is_refused_here(name, arguments, paging):
    fake = FakeOpenFDA(lambda _: 90000)
    for at, status in ((MAX_SKIP, "success"), (MAX_SKIP + 1, "error")):
        assert _run(name, {**arguments, paging: at}, fake)["status"] == status
    assert len(fake.asked) == 1
    declared = _config(name)["parameter"]["properties"][paging]
    assert declared["maximum"] == MAX_SKIP


@pytest.mark.parametrize("at, following", [(24990, 25000), (24995, None)])
def test_no_next_page_is_named_that_openfda_refuses(at, following):
    fake = FakeOpenFDA(lambda _: 90000)
    page = {"offset": at, "limit": 10}
    drug = {"drug_name": "ibuprofen"}

    approvals = _run("OpenFDA_search_drug_approvals", {**drug, **page}, fake)
    assert approvals["metadata"]["next_offset"] == following
    assert approvals["metadata"]["upstream_window_exhausted"] == (following is None)

    labels = _run("FDA_search_drug_labels", {**drug, **page}, fake)["metadata"]
    assert (labels["has_more"], labels["next_offset"]) == (True, following)
    assert ("paging_limit_note" in labels) == (following is None)

    arguments = {**WARFARIN, "skip": at, "limit": 10}
    reports = _run("FAERS_search_adverse_event_reports", arguments, fake)
    assert reports["truncated"] is True
    limit_named = "no offset above 25000" in reports["truncation_note"]
    assert limit_named == (following is None)
