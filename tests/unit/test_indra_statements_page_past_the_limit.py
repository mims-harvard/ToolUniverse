"""INDRA_get_statements could not reach, or even mention, a second page.

Measured live against https://db.indra.bio on 2026-12-28::

    INDRA_get_statements {"agent":"TP53","limit":3,"ev_limit":0}
      -> statements_returned 3, total_evidence 71136, and nothing at all about
         the statements it did not return.

    GET /statements/from_agents?agent=TP53&format=json&ev_limit=0&limit=5
      offset None  next_offset 5   statements_returned 5   statement_limit 500
      ...&offset=5   -> offset 5   next_offset 10   (5 entirely different hashes)
      ...&offset=10  -> offset 10  next_offset 15   (5 more different hashes)

Two measured facts shape the fix. The server's own ``end_of_statements`` is
True on all three of those pages even though more statements plainly follow, so
it cannot be reported; ``next_offset`` is the only reliable signal -- it is
offset+limit while a full page comes back and null once the statements run out
(HEPHL1 at limit=500: 166 statements, next_offset null). And ``limit`` is capped
at 500: asking for 600 silently returns 500.

The wrapper built its params with no ``offset`` and its reply with no
``next_offset``, so the caller could neither see nor fetch anything past the
first page. The outbound assertions matter here: a test that only read the
answer could pass on the broken code.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"


def _config(name="INDRA_get_statements"):
    tools = json.loads((DATA / "indra_tools.json").read_text())
    return next(t for t in tools if t["name"] == name)


def _body(hashes, next_offset, offset=None):
    """Shaped like the live reply, down to the lying end_of_statements."""
    return {
        "statements": {
            h: {
                "type": "Activation",
                "subj": {"name": "TP53"},
                "obj": {"name": "apoptotic process"},
                "belief": 0.83,
                "evidence": [],
            }
            for h in hashes
        },
        "evidence_counts": {h: 100 for h in hashes},
        "source_counts": {h: {"reach": 100} for h in hashes},
        "belief_scores": {h: 0.83 for h in hashes},
        "limit": len(hashes),
        "offset": offset,
        "next_offset": next_offset,
        "statements_returned": len(hashes),
        "total_evidence": 71136,
        "statement_limit": 500,
        # True on every live page of TP53, including pages followed by more.
        "end_of_statements": True,
    }


def _run(arguments, body):
    from tooluniverse.indra_tool import INDRADBTool

    sent = []

    def fake_get(url, params=None, timeout=None):
        sent.append((url, dict(params or {})))
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(body).encode()
        response.headers["Content-Type"] = "application/json"
        response.url = url
        return response

    tool = INDRADBTool(_config())
    with patch("tooluniverse.indra_tool.requests.get", side_effect=fake_get):
        return tool.run(arguments), sent


def test_offset_reaches_the_service():
    first = ["-1387795362974501", "-27798100464261047", "-33549103911399619"]
    second = ["-20425254865787635", "-35025645745312969", "-6599653043739801"]

    _, sent = _run({"agent": "TP53", "limit": 3, "ev_limit": 0}, _body(first, 3))
    assert "offset" not in sent[0][1], (
        f"the first page must not pin an offset: {sent[0][1]}"
    )

    _, sent = _run(
        {"agent": "TP53", "limit": 3, "ev_limit": 0, "offset": 3},
        _body(second, 6, offset=3),
    )
    assert sent[0][1]["offset"] == 3, f"offset never reached the wire: {sent[0][1]}"


def test_the_reply_says_more_exist_and_where_to_ask_for_them():
    hashes = ["-1387795362974501", "-27798100464261047", "-33549103911399619"]
    result, _ = _run({"agent": "TP53", "limit": 3, "ev_limit": 0}, _body(hashes, 3))
    data = result["data"]
    assert data["offset"] == 0
    assert data["next_offset"] == 3
    assert data["more_available"] is True
    assert "offset=3" in data["note"]
    assert "500" in data["note"]


def test_the_last_page_claims_nothing_more():
    result, _ = _run(
        {"agent": "HEPHL1", "limit": 500, "ev_limit": 0},
        _body(["1", "2", "3"], None),
    )
    data = result["data"]
    assert data["next_offset"] is None
    assert data["more_available"] is False
    assert "note" not in data


def test_the_servers_end_of_statements_is_not_reported():
    # It was True on every live page of TP53, pages with more behind them
    # included, so passing it on would tell the caller the opposite of the
    # truth. next_offset is what the tool reads instead.
    hashes = ["-1387795362974501", "-27798100464261047"]
    result, _ = _run({"agent": "TP53", "limit": 2, "ev_limit": 0}, _body(hashes, 2))
    data = result["data"]
    assert "end_of_statements" not in data
    assert data["more_available"] is True


def test_config_declares_the_offset_input_the_paging_fields_and_the_cap():
    cfg = _config()
    params = cfg["parameter"]["properties"]
    assert params["offset"]["type"] == "integer"
    assert "next_offset" in params["offset"]["description"]
    assert "500" in params["limit"]["description"], (
        "INDRA silently caps limit at 500 (asking for 600 returned 500); the "
        "description must say so"
    )

    returned = cfg["return_schema"]["properties"]["data"]["properties"]
    for field in ("offset", "next_offset", "more_available"):
        assert field in returned, f"return_schema does not declare {field}"
