"""MassBank reported "nothing matched" as a malformed-answer error.

MassBank's /records/search endpoint answers a query that matches no spectrum
with HTTP 200 and a bare ``{}`` instead of ``{"data": []}``. Measured live on
2026-12-29::

    GET /MassBank-api/records/search?exact_mass=999999.0&mass_tolerance=0.001
    -> {}
    GET /MassBank-api/records/search?exact_mass=194.0804&mass_tolerance=0.005&contributor=NoSuchContributor
    -> {}
    GET /MassBank-api/records/search?exact_mass=194.0804&mass_tolerance=0.005
    -> {"data": [{"accession": "MSBNK-ACES_SU-AS000088", "atomcount": 24}, ...]}

``fields.extract_path: "data"`` falls back to the whole body when the key is
absent, so the empty object reached the ``client_side_offset`` pager, which
rejects anything that is not a list. Both configs on that endpoint
(MassBank_search_records_advanced and MassBank_spectral_similarity_search)
therefore answered a perfectly ordinary empty result with::

    {"status": "error",
     "error": "MassBank_search_records_advanced: expected an array for client-side pagination"}

which names an internal invariant and tells the caller nothing about their
query. The empty object now becomes the empty match set it is, with the usual
``metadata`` disclosing total_results 0.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.massbank_tool import MassBankTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"
ADVANCED = "MassBank_search_records_advanced"
SIMILARITY = "MassBank_spectral_similarity_search"


def _config(name):
    tools = json.loads((DATA / "massbank_tools.json").read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == name)


def _run(name, arguments, body):
    response = MagicMock(status_code=200, text=json.dumps(body))
    response.json.return_value = body
    response.headers = {"content-type": "application/json; charset=UTF-8"}
    tool = MassBankTool(_config(name))
    with patch("tooluniverse.base_rest_tool.request_with_retry", return_value=response):
        return tool.run(arguments)


@pytest.mark.parametrize(
    "name, arguments",
    [
        (ADVANCED, {"exact_mass": 999999.0, "mass_tolerance": 0.001}),
        (SIMILARITY, {"peak_list": "138.0661;100", "peak_list_threshold": 0.999}),
    ],
)
def test_no_match_is_an_empty_result_not_an_error(name, arguments):
    result = _run(name, arguments, {})
    assert result["status"] == "success", result.get("error")
    assert result["data"] == []
    assert result["count"] == 0
    assert result["metadata"]["total_results"] == 0
    assert result["metadata"]["has_more"] is False
    assert result["metadata"]["result_set_complete"] is True


def test_the_error_no_longer_names_an_internal_invariant():
    result = _run(ADVANCED, {"exact_mass": 999999.0, "mass_tolerance": 0.001}, {})
    assert "client-side pagination" not in json.dumps(result)


def test_matches_are_still_paged_and_counted():
    body = {
        "data": [
            {"accession": "MSBNK-A", "atomcount": 24},
            {"accession": "MSBNK-B", "atomcount": 24},
            {"accession": "MSBNK-C", "atomcount": 25},
        ]
    }
    result = _run(ADVANCED, {"exact_mass": 194.0804, "limit": 2}, body)
    assert result["status"] == "success"
    assert len(result["data"]) == 2
    assert result["total_before_limit"] == 3
    assert result["metadata"]["next_offset"] == 2


def test_a_body_that_is_not_an_array_is_still_refused():
    """Only an EMPTY object is read as "no rows"; a populated one is not data."""
    result = _run(ADVANCED, {"exact_mass": 194.0804}, {"unexpected": "shape"})
    assert result["status"] == "error"
