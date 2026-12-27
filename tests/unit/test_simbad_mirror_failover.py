"""SIMBAD falls over to a working mirror, and says which one answered.

SIMBAD's authoritative host in Strasbourg is down: CDS reports a cybersecurity
incident, and every path under ``simbad.cds.unistra.fr/simbad/`` answers a
branded "Page unavailable - CDS" page with status **404** while the site root
still answers 200. A 404 normally means the request was wrong, so a client that
reads it that way reports a bad request for a host that is simply offline, and
never tries anywhere else.

Both SIMBAD tools therefore walk an ordered list of hosts. These tests pin the
three things that make that worth having:

* the Strasbourg host stays first, so the day the incident ends it is used
  again with no further change;
* its unavailable page counts as "try the next host", not as a 404;
* a mirror's answer is labelled, because a mirror can carry older data -- CDS
  documents the CfA mirror as ingested only to 2026-10-14, and an unlabelled
  answer would let that pass for current.
"""

import json
from pathlib import Path

import pytest
import requests

from tooluniverse.simbad_tool import (
    MIRROR_NOTES,
    SIMBAD_SCRIPT_MIRRORS,
    SIMBAD_TAP_MIRRORS,
    SIMBADAdvancedTool,
    SIMBADTool,
    post_to_first_available_mirror,
)

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"
CONFIGS = {
    config["name"]: config
    for config in json.loads((DATA / "simbad_tools.json").read_text())
}

STRASBOURG = "simbad.cds.unistra.fr"
IDIA = "simbad.idia.ac.za"
CFA = "simbad.cfa.harvard.edu"

UNAVAILABLE_PAGE = (
    '<!doctype html><html lang="en"><head><title>Page unavailable '
    "\u2014 CDS</title></head><body>CDS \u00b7 Strasbourg astronomical Data "
    "Center 404 This page is currently unavailable.</body></html>"
)

SCRIPT_OK = (
    "::script:::::::::::::::::::::::::::::::::::::\n"
    'format object form1 "%IDLIST(1) | %COO(A D;ICRS) | %OTYPE"\n'
    "::data:::::::::::::::::::::::::::::::::::::::\n"
    "M  31 | 00 42 44.330 +41 16 07.50 | AGN\n"
)

TAP_OK = {
    "metadata": [{"name": "main_id"}, {"name": "ra"}],
    "data": [["M  31", 10.68]],
}


class FakeResponse:
    def __init__(self, status_code=200, text="", payload=None):
        self.status_code = status_code
        self.text = text if text else (json.dumps(payload) if payload else "")
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def host_router(by_host):
    """Answer per host, recording the order the hosts were tried in."""
    tried = []

    def fake_post(url, data=None, timeout=None):
        host = url.split("/")[2]
        tried.append(host)
        answer = by_host.get(host)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise AssertionError(f"no fixture for {host}")
        return answer

    fake_post.tried = tried
    return fake_post


# ---------------------------------------------------------------------------
# the list itself
# ---------------------------------------------------------------------------


def test_the_authoritative_host_is_tried_first():
    """CDS is the current data; a mirror is a fallback, never the default."""
    for mirrors in (SIMBAD_SCRIPT_MIRRORS, SIMBAD_TAP_MIRRORS):
        assert mirrors[0].split("/")[2] == STRASBOURG
        assert len(mirrors) >= 2
        assert IDIA in " ".join(mirrors)


def test_every_mirror_in_the_list_has_a_note_or_is_the_original():
    """An unlabelled mirror answer would pass for current data."""
    for mirrors in (SIMBAD_SCRIPT_MIRRORS, SIMBAD_TAP_MIRRORS):
        for url in mirrors:
            host = url.split("/")[2]
            assert host in MIRROR_NOTES, host
    assert MIRROR_NOTES[STRASBOURG] is None
    assert "2026-10-14" in MIRROR_NOTES[CFA]


# ---------------------------------------------------------------------------
# the failover itself
# ---------------------------------------------------------------------------


def test_the_strasbourg_404_page_is_not_mistaken_for_a_bad_request(monkeypatch):
    """Its 404 means the service is offline, so the next host must be tried."""
    fake = host_router(
        {
            STRASBOURG: FakeResponse(404, UNAVAILABLE_PAGE),
            IDIA: FakeResponse(200, "ok"),
        }
    )
    monkeypatch.setattr("tooluniverse.simbad_tool.requests.post", fake)
    response, url, attempts = post_to_first_available_mirror(
        SIMBAD_SCRIPT_MIRRORS, {"script": "x"}, timeout=5
    )
    assert response.status_code == 200
    assert url.split("/")[2] == IDIA
    assert fake.tried == [STRASBOURG, IDIA]
    assert "service unavailable" in attempts[0]


def test_a_gateway_timeout_moves_on(monkeypatch):
    """The CfA mirror answers 504 for both services; that is not an answer."""
    fake = host_router(
        {
            STRASBOURG: FakeResponse(404, UNAVAILABLE_PAGE),
            IDIA: FakeResponse(504, "Gateway Time-out"),
            CFA: FakeResponse(200, "ok"),
        }
    )
    monkeypatch.setattr("tooluniverse.simbad_tool.requests.post", fake)
    response, url, attempts = post_to_first_available_mirror(
        SIMBAD_SCRIPT_MIRRORS, {}, timeout=5
    )
    assert url.split("/")[2] == CFA
    assert response.status_code == 200
    assert any("504" in attempt for attempt in attempts)


def test_a_timeout_or_connection_error_moves_on(monkeypatch):
    fake = host_router(
        {
            STRASBOURG: requests.Timeout("too slow"),
            IDIA: requests.ConnectionError("no route"),
            CFA: FakeResponse(200, "ok"),
        }
    )
    monkeypatch.setattr("tooluniverse.simbad_tool.requests.post", fake)
    _, url, attempts = post_to_first_available_mirror(SIMBAD_TAP_MIRRORS, {}, timeout=5)
    assert url.split("/")[2] == CFA
    assert "timed out" in attempts[0]
    assert "ConnectionError" in attempts[1]


def test_a_real_client_error_is_not_retried_on_every_mirror(monkeypatch):
    """A malformed ADQL query is malformed everywhere; do not spend the hosts."""
    fake = host_router({STRASBOURG: FakeResponse(400, "bad ADQL")})
    monkeypatch.setattr("tooluniverse.simbad_tool.requests.post", fake)
    response, _, _ = post_to_first_available_mirror(SIMBAD_TAP_MIRRORS, {}, timeout=5)
    assert response.status_code == 400
    assert fake.tried == [STRASBOURG]


def test_when_every_host_fails_the_error_names_each_one(monkeypatch):
    fake = host_router(
        {
            STRASBOURG: FakeResponse(404, UNAVAILABLE_PAGE),
            IDIA: requests.Timeout("slow"),
            CFA: FakeResponse(504, "Gateway Time-out"),
        }
    )
    monkeypatch.setattr("tooluniverse.simbad_tool.requests.post", fake)
    result = SIMBADTool(CONFIGS["SIMBAD_query_object"]).run(
        {"query_type": "object_name", "object_name": "M 31"}
    )
    assert result["status"] == "error"
    # error_payload keeps extra context inside ``data``; see utils.error_payload.
    tried = " ".join(result["data"]["mirrors_tried"])
    for host in (STRASBOURG, IDIA, CFA):
        assert host in tried, result
    # Each host's own reason, so "all mirrors down" is not a bare sentence.
    assert "service unavailable" in tried
    assert "timed out" in tried
    assert "504" in tried
    # And where to read about the outage.
    assert "cds.unistra.fr" in json.dumps(result)


# ---------------------------------------------------------------------------
# what a caller is told
# ---------------------------------------------------------------------------


def test_a_script_answer_from_a_mirror_is_labelled(monkeypatch):
    fake = host_router(
        {
            STRASBOURG: FakeResponse(404, UNAVAILABLE_PAGE),
            IDIA: FakeResponse(200, SCRIPT_OK),
        }
    )
    monkeypatch.setattr("tooluniverse.simbad_tool.requests.post", fake)
    result = SIMBADTool(CONFIGS["SIMBAD_query_object"]).run(
        {"query_type": "object_name", "object_name": "M 31"}
    )
    assert result["status"] == "success", result
    assert result["metadata"]["answered_by"] == IDIA
    assert "mirror" in result["metadata"]["mirror_note"]


def test_a_tap_answer_from_a_mirror_is_labelled(monkeypatch):
    fake = host_router(
        {
            STRASBOURG: FakeResponse(404, UNAVAILABLE_PAGE),
            IDIA: FakeResponse(200, payload=TAP_OK),
        }
    )
    monkeypatch.setattr("tooluniverse.simbad_tool.requests.post", fake)
    result = SIMBADAdvancedTool(CONFIGS["SIMBAD_advanced_query"]).run(
        {"adql_query": "SELECT TOP 1 main_id, ra FROM basic", "max_results": 5}
    )
    assert result["status"] == "success", result
    assert result["metadata"]["answered_by"] == IDIA
    assert result["metadata"]["mirror_note"]


def test_an_answer_from_the_original_carries_no_mirror_warning(monkeypatch):
    """When Strasbourg is back, nothing should claim the data may be stale."""
    fake = host_router({STRASBOURG: FakeResponse(200, payload=TAP_OK)})
    monkeypatch.setattr("tooluniverse.simbad_tool.requests.post", fake)
    result = SIMBADAdvancedTool(CONFIGS["SIMBAD_advanced_query"]).run(
        {"adql_query": "SELECT TOP 1 main_id, ra FROM basic", "max_results": 5}
    )
    assert result["metadata"]["answered_by"] == STRASBOURG
    assert result["metadata"]["mirror_note"] is None
    assert fake.tried == [STRASBOURG]


def test_an_explicit_url_pins_one_host(monkeypatch):
    """A caller or test can still force a single address."""
    fake = host_router({CFA: FakeResponse(200, SCRIPT_OK)})
    monkeypatch.setattr("tooluniverse.simbad_tool.requests.post", fake)
    tool = SIMBADTool(
        CONFIGS["SIMBAD_query_object"],
        base_url=f"https://{CFA}/simbad/sim-script",
    )
    result = tool.run({"query_type": "object_name", "object_name": "M 31"})
    assert result["status"] == "success"
    assert fake.tried == [CFA]
