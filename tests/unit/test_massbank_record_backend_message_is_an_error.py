"""MassBank_get_record_by_accession reported a backend failure as a record.

MassBank answers an accession it holds no record for with HTTP 200,
``content-type: application/json`` and the bare JSON string
``"sql: no rows in result set"``. Measured live, the tool returned
``{"status": "success", "data": "sql: no rows in result set"}``: it was the only
one of the five MassBank configs typed ``BaseRESTTool``, and the generic
2xx-but-failed detector returns early for a body that is not a dict.

The config is now typed ``MassBankTool``, which reads the decoded body. The bare
string is still legitimate for the BibTeX/plain-text configs on the same base, so
``BaseRESTTool._declared_failure`` is deliberately left alone.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.massbank_tool import MassBankTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"
RECORD = "MassBank_get_record_by_accession"


def _config(name=RECORD):
    tools = json.loads((DATA / "massbank_tools.json").read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == name)


def _run(arguments, body, name=RECORD, status_code=200):
    response = MagicMock(status_code=status_code, text=json.dumps(body))
    response.json.return_value = body
    response.headers = {"content-type": "application/json; charset=UTF-8"}
    tool = MassBankTool(_config(name))
    with patch("tooluniverse.base_rest_tool.request_with_retry", return_value=response):
        return tool.run(arguments)


def test_the_config_is_served_by_the_class_that_reads_the_body():
    assert _config()["type"] == "MassBankTool"


def test_a_backend_message_in_place_of_a_record_is_an_error():
    result = _run({"accession": "NOPE"}, "sql: no rows in result set")
    assert result["status"] == "error"
    assert "NOPE" in result["error"]
    assert "sql: no rows in result set" in result["error"]
    assert not isinstance(result.get("data"), str)


def test_a_real_record_is_returned_unchanged():
    record = {
        "accession": "MSBNK-Athens_Univ-AU276601",
        "title": "Caffeine; LC-ESI-QTOF; MS2; CE: 10 eV; R=35000; [M+H]+",
        "compound": {"formula": "C8H10N4O2", "mass": 194.0803756},
    }
    result = _run({"accession": "MSBNK-Athens_Univ-AU276601"}, record)
    assert result["status"] == "success"
    assert result["data"]["accession"] == "MSBNK-Athens_Univ-AU276601"
    assert result["data"]["compound"]["formula"] == "C8H10N4O2"


def test_the_search_tools_still_sort_their_matches():
    result = _run(
        {"formula": "C9H8O4"},
        [
            {"accession": "MSBNK-B", "score": 0.1},
            {"accession": "MSBNK-A", "score": 0.9},
        ],
        name="MassBank_search_by_formula",
    )
    assert result["status"] == "success"
    assert [row["accession"] for row in result["data"]] == ["MSBNK-A", "MSBNK-B"]
