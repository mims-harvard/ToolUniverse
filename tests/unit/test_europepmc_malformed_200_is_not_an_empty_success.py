"""EuropePMC_search_articles reported an upstream glitch as "0 results, success".

Observed live: a query that normally has 66,695 hits came back as ``count: 0`` with
``total_results: None`` and no error. Europe PMC had answered HTTP 200 with a body that
was not a search response (no ``hitCount``, no ``resultList``), which the tool read as an
empty result list. A genuine empty search carries ``hitCount: 0``. A body with neither is
now retried once and, if it is still not a search response, reported as a top-level
error (``status: "error"``, ``retryable: true``) rather than a success-wrapped fake
article -- the same envelope the tool uses for a missing ``query`` and for a read
timeout, so a caller checking ``status == "success"`` cannot read an outage as data.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.europe_pmc_tool import EuropePMCTool

pytestmark = pytest.mark.unit

GOOD = {
    "hitCount": 66695,
    "resultList": {
        "result": [
            {"id": "MED1", "source": "MED", "title": "Article", "pubYear": "2026"}
        ]
    },
}


def _response(payload, status=200):
    response = MagicMock(status_code=status)
    response.json.return_value = payload
    return response


def _run(bodies):
    """Serve ``bodies`` to successive core requests; lite requests get the good body."""
    core_bodies = list(bodies)
    calls = {"core": 0}

    def fake(session, method, url, params=None, **kwargs):
        if params["resultType"] == "lite":
            return _response(GOOD)
        calls["core"] += 1
        return _response(core_bodies.pop(0))

    tool = EuropePMCTool({"name": "EuropePMC_search_articles"})
    with (
        patch("tooluniverse.europe_pmc_tool.request_with_retry", side_effect=fake),
        patch("time.sleep"),
    ):
        result = tool.run(
            {"query": "bacterial antibiotic resistance evolution", "limit": 5}
        )
    return result, calls["core"]


def test_a_body_that_is_not_a_search_response_twice_is_a_retryable_error():
    result, core_calls = _run([{"version": "6.9"}, {"version": "6.9"}])
    assert core_calls == 2  # one retry
    # Surfaced as a top-level error, not a success-wrapped Error row.
    assert result["status"] == "error" and result["retryable"] is True
    assert "unexpected response" in result["error"]
    assert "data" not in result


def _run_core_response(core_response):
    """Serve a single prepared core response; lite requests get the good body."""

    def fake(session, method, url, params=None, **kwargs):
        if params["resultType"] == "lite":
            return _response(GOOD)
        return core_response

    tool = EuropePMCTool({"name": "EuropePMC_search_articles"})
    with (
        patch("tooluniverse.europe_pmc_tool.request_with_retry", side_effect=fake),
        patch("time.sleep"),
    ):
        return tool.run({"query": "ceftazidime avibactam CRE", "limit": 5})


def test_an_upstream_503_is_a_top_level_retryable_error_not_a_fake_article():
    """A 503 from Europe PMC must not be reported as status:success with a single
    article titled "Error" (two personas hit this live). It is the same top-level
    error envelope as a missing query or a read timeout."""
    resp = MagicMock(status_code=503)
    resp.reason = "Service Temporarily Unavailable"
    result = _run_core_response(resp)
    assert result["status"] == "error"
    assert result["retryable"] is True
    assert "503" in result["error"]
    assert result["reason"] == "Service Temporarily Unavailable"
    assert "data" not in result


def test_a_non_retryable_upstream_status_is_reported_as_not_retryable():
    resp = MagicMock(status_code=404)
    resp.reason = "Not Found"
    result = _run_core_response(resp)
    assert result["status"] == "error"
    assert result["retryable"] is False
    assert "404" in result["error"]


def test_a_transient_bad_body_recovers_on_the_retry():
    result, core_calls = _run([{"version": "6.9"}, GOOD])
    assert core_calls == 2
    assert result["metadata"]["total_results"] == 66695
    assert result["data"][0]["title"] == "Article"


def test_a_real_empty_result_is_still_an_empty_success_without_a_retry():
    empty = {"hitCount": 0, "resultList": {"result": []}}
    result, core_calls = _run([empty])
    assert core_calls == 1
    assert result["status"] == "success" and result["data"] == []
    assert result["metadata"]["total_results"] == 0


def test_a_normal_response_makes_a_single_core_request():
    result, core_calls = _run([GOOD])
    assert core_calls == 1
    assert result["metadata"]["total_results"] == 66695
