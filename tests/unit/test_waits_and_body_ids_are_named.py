"""A refusal says what it already cost, and an id says which body it means.

Two unrelated tools, one shape of defect: the caller is left to infer
something the tool knows.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tooluniverse.openalex_tool import _upstream_error

_CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "jpl_horizons_tools.json"
)


def _response(status_code, *, attempts=None, elapsed=None, text=""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.headers = {}
    resp.json.side_effect = ValueError("not json")
    if attempts is None:
        # A response that never went through request_with_retry carries
        # neither attribute; getattr must find nothing, not a MagicMock.
        del resp.tooluniverse_attempts
        del resp.tooluniverse_elapsed_seconds
    else:
        resp.tooluniverse_attempts = attempts
        resp.tooluniverse_elapsed_seconds = elapsed
    return resp


@pytest.mark.unit
def test_a_rate_limit_says_how_long_it_was_already_waited_out():
    """Measured: 60.1 s of retrying reached the caller as a bare 429."""
    result = _upstream_error(
        _response(429, attempts=3, elapsed=60.1, text="Retry-After 38"),
        "https://api.openalex.org/works",
    )

    assert result["status"] == "error"
    assert "3 attempts" in result["error"]
    assert "60" in result["error"]


@pytest.mark.unit
def test_a_single_attempt_adds_nothing_to_the_message():
    """A first-try refusal cost no waiting, so it says none."""
    result = _upstream_error(
        _response(400, attempts=1, elapsed=0.3), "https://api.openalex.org/works"
    )

    assert "attempt" not in result["error"]
    assert "Refused" not in result["error"]


@pytest.mark.unit
def test_a_response_that_never_retried_is_left_alone():
    """Not every caller of this builder goes through request_with_retry."""
    result = _upstream_error(_response(404), "https://api.openalex.org/works")

    assert result["error"] == "OpenAlex API error: HTTP 404"


def _jpl(name):
    for tool in json.loads(_CONFIG.read_text(encoding="utf-8")):
        if tool["name"] == name:
            return tool
    raise AssertionError(f"{name} is not in {_CONFIG}")


@pytest.mark.unit
def test_no_jpl_description_says_a_bare_1_is_ceres():
    """Measured 2026-12-28: COMMAND='1' returns Mercury, not Ceres.

    Horizons reads a bare 1-10 as a major body or barycenter and answers for
    it under status success, so a caller following the old text got a
    confident, wrong answer for the wrong planet. '1;' is Ceres.
    """
    blob = _CONFIG.read_text(encoding="utf-8")

    for wrong in ("1=Ceres", "'1' for Ceres", "Ceres: '1'", '"1" for Ceres'):
        assert wrong not in blob, f"{wrong} is the Mercury barycenter"


@pytest.mark.unit
def test_the_body_id_parameter_says_a_small_body_takes_a_semicolon():
    body_data = _jpl("JPLHorizons_get_body_data")
    command = body_data["parameter"]["properties"]["COMMAND"]["description"]

    assert "semicolon" in command
    assert "1;" in command, "the caller needs the form that works"
    assert "Mercury" in command, "and what the bare form returns instead"


@pytest.mark.unit
def test_the_tool_description_carries_the_same_rule():
    """The description is what an agent reads before choosing a value."""
    assert "semicolon" in _jpl("JPLHorizons_get_body_data")["description"]
