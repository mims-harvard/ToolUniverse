"""Unit test for what request_with_retry does with a long Retry-After.

The wait happens outside the per-request timeout, so an oversized value (e.g.
"Retry-After: 3600") must not be slept through: the tool would block far past
its own timeout.

Until 2026-12-28 the code clamped such a value to ``max_retry_after_seconds``
and retried anyway, although its own comment said "If the server wants a long
wait it isn't a 'transient' retry -- fail fast and let the caller retry later."
Clamping guarantees the retry arrives before the server is ready, so the wait
buys an answer that cannot come: measured for ``openalex_search_works`` against
"Retry-After: 38", three requests, two 30 s sleeps, 60.1 s of waiting, then an
error. The seconds belong to the caller, who can decide whether to wait them;
the upstream body already says how many.
"""

from unittest.mock import MagicMock

import pytest

import tooluniverse.http_utils as hu


class _FakeSession:
    """Returns 429+Retry-After on the first call, then 200."""

    def __init__(self, retry_after):
        self.calls = 0
        self.retry_after = retry_after

    def request(self, *args, **kwargs):
        self.calls += 1
        resp = MagicMock()
        if self.calls == 1:
            resp.status_code = 429
            resp.headers = {"Retry-After": self.retry_after}
        else:
            resp.status_code = 200
            resp.headers = {}
        return resp


@pytest.mark.unit
def test_a_retry_after_past_the_cap_is_handed_back_at_once(monkeypatch):
    slept = []
    monkeypatch.setattr(hu.time, "sleep", lambda s: slept.append(s))
    session = _FakeSession("3600")

    resp = hu.request_with_retry(
        session, "GET", "http://example", max_retry_after_seconds=30.0
    )

    assert resp.status_code == 429, "the refusal is the answer, not a retry"
    assert slept == [], "no part of a 3600 s wait belongs inside the call"
    assert session.calls == 1, "a retry the server refused in advance is waste"


@pytest.mark.unit
def test_the_caller_can_still_see_what_the_refusal_cost(monkeypatch):
    """However it ended, the attempt count and seconds are on the response."""
    monkeypatch.setattr(hu.time, "sleep", lambda s: None)

    resp = hu.request_with_retry(
        _FakeSession("3600"), "GET", "http://example", max_retry_after_seconds=30.0
    )

    assert resp.tooluniverse_attempts == 1
    assert isinstance(resp.tooluniverse_elapsed_seconds, float)


@pytest.mark.unit
def test_a_retry_after_within_the_cap_is_still_waited_out(monkeypatch):
    slept = []
    monkeypatch.setattr(hu.time, "sleep", lambda s: slept.append(s))
    session = _FakeSession("2")

    resp = hu.request_with_retry(
        session, "GET", "http://example", max_retry_after_seconds=30.0
    )

    # ~2s honoured (plus tiny jitter), well under the cap.
    assert 2.0 <= slept[0] <= 2.5
    assert resp.status_code == 200
    assert session.calls == 2


@pytest.mark.unit
def test_a_retry_after_exactly_at_the_cap_is_waited_out(monkeypatch):
    """The boundary belongs to the retry, not to the caller."""
    slept = []
    monkeypatch.setattr(hu.time, "sleep", lambda s: slept.append(s))
    session = _FakeSession("30")

    resp = hu.request_with_retry(
        session, "GET", "http://example", max_retry_after_seconds=30.0
    )

    assert slept and 30.0 <= slept[0] <= 30.2
    assert resp.status_code == 200
    assert session.calls == 2


@pytest.mark.unit
def test_a_retry_with_no_retry_after_header_is_unaffected(monkeypatch):
    """Only a header the server actually sent can end the retries early."""
    slept = []
    monkeypatch.setattr(hu.time, "sleep", lambda s: slept.append(s))

    class _NoHeader(_FakeSession):
        def request(self, *args, **kwargs):
            resp = super().request(*args, **kwargs)
            resp.headers = {}
            return resp

    session = _NoHeader("")
    resp = hu.request_with_retry(
        session, "GET", "http://example", max_retry_after_seconds=30.0
    )

    assert resp.status_code == 200
    assert session.calls == 2
    assert slept and slept[0] < 1.0, "ordinary backoff, not a Retry-After wait"
