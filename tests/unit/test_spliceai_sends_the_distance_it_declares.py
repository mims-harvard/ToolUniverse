"""SpliceAI and Pangolin declared a scanning distance neither tool ever sent.

Measured live on 2026-12-28 against the SpliceAI Lookup services. Both echo
``distance``, so this is checkable without a key::

    GET .../spliceai/?hg=38&variant=10-87894077-C-T
        -> distance 500   DS_AL "0.172"  DP_AL -59
    GET .../spliceai/?hg=38&variant=10-87894077-C-T&distance=50
        -> distance 50    DS_AL "0.043"  DP_AL -13
    GET .../spliceai/?hg=38&variant=10-87894077-C-T&distance=500
        -> scores byte-identical to sending nothing
    GET .../pangolin/?hg=38&variant=10-87894077-C-T
        -> distance 500   (not the 1000 the schema claimed)

The schemas said ``default: 50`` for SpliceAI and ``default: 1000`` for
Pangolin, and the code sent the parameter only ``if "distance" in arguments``.
A JSON-Schema default is descriptive -- nothing injects it -- so the real
scanning distance was always the server's 500, and the two numbers in the docs
were simply wrong. They are not cosmetic: the same variant scores 0.043 for
acceptor loss at 50 against 0.172 at 500.

The fix declares 500 and sends it, rather than starting to send 50/1000, which
would silently change every existing caller's answers. Sending 500 was measured
to be identical to sending nothing, so no answer moves.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"

SPLICEAI_BODY = {
    "variant": "10-87894077-C-T",
    "hg": "38",
    "genomeVersion": "38",
    "distance": 500,
    "mask": 0,
    "scores": [
        {
            "DS_AG": "0.000",
            "DS_AL": "0.172",
            "DS_DG": "0.000",
            "DS_DL": "0.236",
            "DP_AL": -59,
            "g_name": "PTEN",
            "t_id": "ENST00000371953.8",
        }
    ],
}

PANGOLIN_BODY = {
    "variant": "10-87894077-C-T",
    "hg": "38",
    "genomeVersion": "38",
    "distance": 500,
    "mask": "False",
    "scores": [{"DS_SG": "0.025", "DS_SL": "-0.057", "g_name": "PTEN"}],
}


def _config(name):
    tools = json.loads((DATA / "spliceai_tools.json").read_text())
    return next(t for t in tools if t["name"] == name)


def _run(name, arguments, body):
    from tooluniverse.spliceai_tool import SpliceAITool

    sent = []

    def fake_get(url, params=None, timeout=None):
        sent.append((url, dict(params or {})))
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(body).encode()
        response.headers["Content-Type"] = "application/json"
        response.url = url
        return response

    tool = SpliceAITool(_config(name))
    with patch("tooluniverse.spliceai_tool.requests.get", side_effect=fake_get):
        return tool.run(arguments), sent


@pytest.mark.parametrize(
    "name,body",
    [
        ("SpliceAI_predict_splice", SPLICEAI_BODY),
        ("SpliceAI_predict_pangolin", PANGOLIN_BODY),
    ],
)
def test_distance_is_on_the_wire_even_when_the_caller_omits_it(name, body):
    result, sent = _run(name, {"variant": "10-87894077-C-T"}, body)
    assert result["status"] == "success"
    assert len(sent) == 1
    params = sent[0][1]
    assert params["distance"] == 500, (
        "the declared default must be sent, not left to the server: "
        f"params were {params}"
    )


@pytest.mark.parametrize(
    "name,body",
    [
        ("SpliceAI_predict_splice", SPLICEAI_BODY),
        ("SpliceAI_predict_pangolin", PANGOLIN_BODY),
    ],
)
def test_a_caller_supplied_distance_still_wins(name, body):
    _, sent = _run(name, {"variant": "10-87894077-C-T", "distance": 50}, body)
    assert sent[0][1]["distance"] == 50


@pytest.mark.parametrize(
    "name", ["SpliceAI_predict_splice", "SpliceAI_predict_pangolin"]
)
def test_the_declared_default_is_the_measured_server_default(name):
    distance = _config(name)["parameter"]["properties"]["distance"]
    assert distance["default"] == 500, (
        "SpliceAI Lookup applies 500 when distance is absent (measured on the "
        "hg37 and hg38 endpoints of both services on 2026-12-28); the schema "
        "claimed 50 for SpliceAI and 1000 for Pangolin"
    )
    assert "500" in distance["description"]


@pytest.mark.parametrize(
    "name,body,expected",
    [
        ("SpliceAI_predict_splice", SPLICEAI_BODY, 0),
        ("SpliceAI_predict_pangolin", PANGOLIN_BODY, 0),
    ],
)
def test_mask_is_still_only_sent_when_asked_for(name, body, expected):
    # Left alone deliberately: the declared default (false) agrees with the
    # server, which answers mask 0 / "False" when nothing is sent.
    _, sent = _run(name, {"variant": "10-87894077-C-T"}, body)
    assert "mask" not in sent[0][1]
    _, sent = _run(name, {"variant": "10-87894077-C-T", "mask": False}, body)
    assert sent[0][1]["mask"] == expected
