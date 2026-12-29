"""DeepGO was pinned to a superseded model and never said which model ran.

Measured against POST https://deepgo.cbrc.kaust.edu.sa/deepgo/api/create on
2026-12-28:

    version "1.0.26"  -> HTTP 201 (the pin; still accepted)
    version "latest"  -> HTTP 201, body says "version": "1.0.30"
    version "1.0.30"  -> HTTP 201
    version "1.0.31"  -> HTTP 400 {"version":["Version does not exist"]}

The pin was not cosmetic. For one 65-aa sequence at threshold 0.1, 1.0.26
returned 9 Cellular Component terms (top GO:0110165 at 0.350018164515495) and
1.0.30 returned 3 (top GO:0110165 at 0.402393178939819). Every response carries
the version it used, so the tool now asks for "latest" and returns that version
as data["model_version"] -- hard-pinning 1.0.30 would only recreate the
staleness, and without the echo a result could not be cited.

Offline: `requests.post` is patched.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import deepgo_tool as D

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"

SEQUENCE = "MKTVRQERLKSIVRILERSKEPVSGAQLAEELSVSRQVIVQDIAYLRSLGYNIVATPRGYVLAGG"


def _tool():
    return D.DeepGOTool(
        {
            "name": "DeepGO_predict_function",
            "type": "DeepGOTool",
            "fields": {"operation": "predict_function"},
        }
    )


def _response(served_version="1.0.30", functions=None):
    """What the service answers when asked for "latest"."""
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.status_code = 201
    response.json.return_value = {
        "uuid": "a-uuid",
        "version": served_version,
        "data_format": "fasta",
        "threshold": 0.1,
        "predictions": [
            {
                "protein_info": "query",
                "functions": functions
                if functions is not None
                else [
                    {
                        "name": "Cellular Component",
                        "functions": [
                            ["GO:0110165", "cellular anatomical structure", 0.402393]
                        ],
                    }
                ],
            }
        ],
    }
    return response


def test_the_request_asks_the_service_for_its_newest_model():
    with patch.object(D.requests, "post", return_value=_response()) as post:
        result = _tool().run({"sequence": SEQUENCE, "threshold": 0.1})

    assert result["status"] == "success"
    assert post.call_args.kwargs["json"]["version"] == "latest"
    assert post.call_args.kwargs["json"]["version"] != "1.0.26"


def test_the_version_the_service_used_comes_back_with_the_scores():
    """ "latest" moves, so a result is only citable with the version it hit."""
    with patch.object(D.requests, "post", return_value=_response("1.0.30")):
        result = _tool().run({"sequence": SEQUENCE, "threshold": 0.1})

    assert result["data"]["model_version"] == "1.0.30"


def test_a_later_model_is_echoed_without_a_code_change():
    """When the service moves on, the caller sees the new version, not a pin."""
    with patch.object(D.requests, "post", return_value=_response("1.0.42")):
        result = _tool().run({"sequence": SEQUENCE, "threshold": 0.1})

    assert result["data"]["model_version"] == "1.0.42"


def test_an_empty_prediction_still_names_the_model():
    empty = _response("1.0.30")
    empty.json.return_value["predictions"] = []
    with patch.object(D.requests, "post", return_value=empty):
        result = _tool().run({"sequence": SEQUENCE, "threshold": 0.1})

    assert result["status"] == "success"
    assert result["data"]["model_version"] == "1.0.30"


def test_the_returned_model_version_is_declared():
    config = next(
        t
        for t in json.loads((DATA / "deepgo_tools.json").read_text())
        if t["name"] == "DeepGO_predict_function"
    )
    data_schema = config["return_schema"]["properties"]["data"]["properties"]
    assert "model_version" in data_schema
    assert "1.0.26" not in json.dumps(config)
