"""An upstream failure must not read as "nothing found" (or crash the tool).

Two live findings, 2026-12-24:

* ``scholar.archive.org/fatcat/search`` answered HTTP 200 with a 462-byte
  "Archive-It is Currently Unavailable" page for every query. It parses to
  zero releases, so ``Fatcat_search_scholar`` returned
  ``status: success, data: [], complete: true`` -- "no papers match 'machine
  learning'".
* A Monarch 502 (or any non-JSON body) reached ``MonarchTool.run`` as the bare
  ``False`` the compatibility wrapper returns and raised
  ``TypeError: argument of type 'bool' is not iterable``, while the upstream
  diagnosis was printed to stdout where no caller could read it. In
  ``get_joint_associated_diseases_by_HPO_ID_list`` the same failure was counted
  as a phenotype with no diseases, so an outage produced an empty differential.
"""

from unittest.mock import Mock, patch

import pytest

from tooluniverse.fatcat_tool import FatcatScholarTool
from tooluniverse.restful_tool import (
    MonarchDiseasesForMultiplePhenoTool,
    MonarchTool,
)

pytestmark = pytest.mark.unit

_OUTAGE_HTML = (
    '<html lang="en"><head><title>Archive-It Error</title></head><body>'
    "<h1>Archive-It is Currently Unavailable</h1></body></html>"
)


def _response(text="", status=200):
    response = Mock(status_code=status, text=text)
    response.raise_for_status.return_value = None
    return response


def test_fatcat_outage_page_is_an_error_not_an_empty_result_set():
    """An HTTP 200 outage page must not be returned as zero hits."""
    with patch(
        "tooluniverse.fatcat_tool.requests.get",
        return_value=_response(_OUTAGE_HTML),
    ):
        result = FatcatScholarTool({"name": "Fatcat_search_scholar"}).run(
            {"query": "machine learning", "max_results": 2}
        )

    assert result["status"] == "error"
    assert "Archive-It Error" in result["error"]


def test_fatcat_release_page_outage_is_not_complete_metadata():
    """A release page with no citation meta is not a sparse record."""
    search_html = (
        '<html><body><a href="/fatcat/release/abc">A long enough title here</a>'
        "</body></html>"
    )
    responses = [_response(search_html), _response(_OUTAGE_HTML)]

    with patch(
        "tooluniverse.fatcat_tool.requests.get",
        side_effect=lambda *a, **k: responses.pop(0),
    ):
        result = FatcatScholarTool({"name": "Fatcat_search_scholar"}).run(
            {"query": "machine learning", "max_results": 1}
        )

    assert result["status"] == "success"
    record = result["data"][0]
    assert record["metadata_complete"] is False
    assert record["metadata_error"]
    assert result["metadata"]["metadata_fetch_failures"] == 1


def _monarch(name="Monarch_get_gene_phenotypes"):
    return MonarchTool(
        {
            "name": name,
            "tool_url": "/association",
            "parameter": {"properties": {}},
            "query_schema": {"subject": None, "limit": 20, "offset": 0},
        }
    )


def test_monarch_non_json_response_is_returned_as_an_error_value():
    """A 502 from Monarch is an error value, not a TypeError."""
    with patch(
        "tooluniverse.restful_tool.execute_RESTful_query_detailed",
        return_value=(False, "HTTP 502: <html>502 Bad Gateway</html>"),
    ):
        result = _monarch().run({"subject": "HGNC:6121", "limit": 5})

    assert result["status"] == "error"
    assert "502" in result["error"]


def _multi_pheno():
    return MonarchDiseasesForMultiplePhenoTool(
        {
            "name": "get_joint_associated_diseases_by_HPO_ID_list",
            "tool_url": "/association",
            "parameter": {"properties": {}},
            "query_schema": {
                "HPO_ID_list": None,
                "object": None,
                "limit": 20,
                "offset": 0,
            },
        }
    )


def test_every_phenotype_leg_failing_is_an_error_not_an_empty_differential():
    """No leg could be queried, so there is no intersection to report."""
    with patch(
        "tooluniverse.restful_tool.execute_RESTful_query_detailed",
        return_value=(False, "HTTP 502: <html>502 Bad Gateway</html>"),
    ):
        result = _multi_pheno().run(
            {"HPO_ID_list": ["HP:0001250", "HP:0002524"], "limit": 5}
        )

    assert isinstance(result, dict)
    assert result["status"] == "error"
    assert "HP:0001250" in result["error"]


def test_a_failed_leg_is_disclosed_rather_than_counted_as_no_associations():
    """A failed leg is unknown, not a phenotype without diseases."""

    def fake(endpoint_url, variables):
        if variables.get("object") == "HP:0001250":
            return (
                {
                    "total": 1,
                    "items": [
                        {"subject": "MONDO:0001", "subject_label": "disease one"}
                    ],
                },
                None,
            )
        return False, "HTTP 502: <html>502 Bad Gateway</html>"

    with patch(
        "tooluniverse.restful_tool.execute_RESTful_query_detailed",
        side_effect=fake,
    ):
        result = _multi_pheno().run(
            {"HPO_ID_list": ["HP:0001250", "HP:0002524"], "limit": 5}
        )

    assert result["diseases"] == ["disease one"]
    assert "HP:0002524" in result["warning"]
    assert "no known disease association" not in result["warning"]


def test_a_leg_whose_second_page_failed_is_truncated_not_excluded():
    """A partly read leg IS in the intersection, so it must not be called excluded."""
    first_page = {
        "total": 600,
        "items": [
            {"subject": "MONDO:%04d" % i, "subject_label": "disease %04d" % i}
            for i in range(500)
        ],
    }

    def fake(endpoint_url, variables):
        if variables.get("object") == "HP:0001250":
            if variables.get("offset", 0) == 0:
                return first_page, None
            return False, "HTTP 502: <html>502 Bad Gateway</html>"
        return (
            {
                "total": 1,
                "items": [{"subject": "MONDO:0001", "subject_label": "disease 0001"}],
            },
            None,
        )

    with patch(
        "tooluniverse.restful_tool.execute_RESTful_query_detailed",
        side_effect=fake,
    ):
        result = _multi_pheno().run(
            {"HPO_ID_list": ["HP:0001250", "HP:0002524"], "limit": 5}
        )

    assert result["diseases"] == ["disease 0001"]
    warning = result["warning"]
    assert "truncated" in warning.lower()
    assert "500 of 600" in warning
    assert "left out of the intersection" not in warning
    assert "no disease associations found" not in warning.lower()
