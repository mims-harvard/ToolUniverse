"""dbGaP's bare ``title`` matches only titles that begin with the text."""

from unittest.mock import Mock, patch

import pytest

from tooluniverse.dbgap_tool import DbGaPTool

pytestmark = pytest.mark.unit

# Titles recorded from the live service on 2026-12-28, as it stores them.
TITLES = [
    "Diabetes Prevention Program Genetics (DPPG)",
    "Diabetes Multi-Omic Investigation of Drug Response (DIAMOND)",
    "Search for Susceptibility Genes for Diabetic Nephropathy in Type 1 Diabetes "
    "(GoKinD study participants), GAIN",
    "Genetics Consortium for Late Onset of Alzheimer&#39;s Disease (LOAD CIDR Project)",
]


def _dbgap(_url, params=None, timeout=None):
    """Answer the way dbGaP's FHIR server does."""
    if "title:contains" in params:
        text = params["title:contains"].replace("\\,", ",").lower()
        found = [t for t in TITLES if text in t.lower()]
    else:
        found = [t for t in TITLES if t.lower().startswith(params["title"].lower())]
    return _response(
        {
            "resourceType": "Bundle",
            "total": len(found),
            "entry": [{"resource": {"id": "phs1", "title": t}} for t in found],
        }
    )


def _response(body):
    return Mock(status_code=200, json=Mock(return_value=body))


def _run(arguments, get=_dbgap, operation="search_studies"):
    tool = DbGaPTool({"name": "DbGaP", "fields": {"operation": operation}})
    with patch("tooluniverse.dbgap_tool.requests.get", side_effect=get) as sent:
        return tool.run(arguments), sent


def test_the_text_is_found_anywhere_in_the_title():
    result, _ = _run({"query": "diabetes"})
    assert result["metadata"]["total_matching"] == 3


def test_an_apostrophe_matches_the_entity_dbgap_stores():
    result, _ = _run({"query": "Alzheimer's"})
    assert [row["title"] for row in result["data"]] == [
        "Genetics Consortium for Late Onset of Alzheimer's Disease (LOAD CIDR Project)"
    ]


def test_a_comma_is_sent_as_text_and_not_as_or():
    """Unescaped, 'participants), GAIN' also found every title with 'gain'."""
    result, sent = _run({"query": "participants), GAIN"})
    assert sent.call_args.kwargs["params"]["title:contains"] == "participants)\\, GAIN"
    assert result["metadata"]["total_matching"] == 1


@pytest.mark.parametrize(
    "operation,arguments",
    [("search_studies", {"query": "diabetes"}), ("get_study", {"phs_id": "phs000681"})],
)
def test_an_answer_of_another_kind_is_an_error_that_does_not_deny_the_study(
    operation, arguments
):
    outage = {"resourceType": "OperationOutcome"}
    result, _ = _run(arguments, lambda *a, **k: _response(outage), operation)
    assert result["status"] == "error" and "did not answer" in result["error"]
