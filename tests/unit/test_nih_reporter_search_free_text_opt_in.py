"""A RePORTER search carries the two long free-text blocks only on request.

Defect this covers
------------------
``NIHReporter_search_projects`` promises, verbatim, "Full-text search NIH
RePORTER ... across project title, terms, and abstract ... Returns each
project's project_num and appl_id for use with NIHReporter_get_project." It
names the follow-up tool and never promises the abstracts themselves. Measured
live 2026-12-28, ``{"query": "base editing", "limit": 25}`` answered 119,904
characters for 25 hits, of which ``abstract`` was 68,770 (57.4%) and
``public_health_relevance`` -- the Project Narrative, a second whole free-text
block -- a further 15,639 (13.0%): 70.4% of the answer together. Against the
hosted service's 50,000-character cap on one answer, 9 of those 25 projects
reached the caller; without ``abstract`` 24 did, without both 25.

Both fields hang off one switch on purpose. Gating only ``abstract`` leaves the
Project Narrative behind, and that 13% is exactly the difference between 24 of
25 projects and all 25.

``_summarize`` is shared with ``_get_project``, which asks for one record by its
own identifier -- there the text IS the record -- so that path is unchanged and
is asserted here to stay that way.

Everything mocks the HTTP layer; no network. See ``_no_network``.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.nih_reporter_tool import NIHReporterTool

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _no_network(disable_network):
    """Autouse, so a test added later cannot reach RePORTER by accident."""
    return None


ABSTRACT = "A long scientific abstract. " * 40
PHR = "The Project Narrative, a second long free-text block. " * 20

PROJECT = {
    "project_num": "5R01GM999999-02",
    "core_project_num": "R01GM999999",
    "appl_id": 11326711,
    "project_title": "Base editing of the mitochondrial genome",
    "contact_pi_name": "DOE, JANE",
    "principal_investigators": [
        {"profile_id": 1, "full_name": "DOE, JANE", "is_contact_pi": True}
    ],
    "organization": {"org_name": "SOME UNIVERSITY", "org_state": "MA"},
    "agency_ic_admin": {"name": "NIGMS"},
    "fiscal_year": 2024,
    "award_amount": 500000,
    "abstract_text": ABSTRACT,
    "phr_text": PHR,
    "project_detail_url": "https://reporter.nih.gov/project-details/11326711",
}


def _tool(operation):
    return NIHReporterTool(
        {
            "name": f"NIHReporter_{operation}",
            "type": "NIHReporterTool",
            "fields": {"operation": operation},
        }
    )


def _post(payload):
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.json.return_value = payload
    return patch("tooluniverse.nih_reporter_tool.requests.post", return_value=response)


def _search(**arguments):
    payload = {"results": [dict(PROJECT)], "meta": {"total": 10339}}
    with _post(payload):
        return _tool("search_projects").run({"query": "base editing", **arguments})


def test_search_rows_carry_neither_free_text_block_by_default():
    result = _search()
    row = result["data"][0]

    assert "abstract" not in row, (
        "the abstract was 57% of a measured 25-project answer and the "
        "description does not promise it"
    )
    assert "public_health_relevance" not in row, (
        "the Project Narrative is the other 13%; gating only the abstract "
        "leaves it behind"
    )
    # Everything a caller follows the row with survives.
    assert row["project_num"] == "5R01GM999999-02"
    assert row["appl_id"] == 11326711
    assert row["title"] == "Base editing of the mitochondrial genome"
    assert row["award_amount"] == 500000


def test_the_omission_is_stated_and_names_the_switch():
    metadata = _search()["metadata"]

    assert metadata["include_abstract"] is False
    note = metadata["note"]
    assert "include_abstract" in note, "a silent omission is the defect itself"
    assert "abstract" in note and "public_health_relevance" in note
    assert "NIHReporter_get_project" in note


def test_include_abstract_carries_both_blocks():
    row = _search(include_abstract=True)["data"][0]

    assert row["abstract"] == ABSTRACT
    assert row["public_health_relevance"] == PHR
    assert _search(include_abstract=True)["metadata"]["include_abstract"] is True


def test_get_project_still_returns_the_text_unasked():
    """One record fetched by its own identifier: the text is the record."""
    payload = {"results": [dict(PROJECT)]}
    with _post(payload):
        result = _tool("get_project").run({"project_num": "5R01GM999999-02"})

    assert result["data"]["abstract"] == ABSTRACT
    assert result["data"]["public_health_relevance"] == PHR
