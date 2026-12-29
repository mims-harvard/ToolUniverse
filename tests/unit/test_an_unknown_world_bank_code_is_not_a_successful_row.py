"""An invalid World Bank country or indicator code must not read as success.

The World Bank API answers HTTP 200 for a code it does not know, with no
``status`` field to read -- just
``[{"message": [{"id": "120", "key": "Invalid value", "value": "The provided
parameter value is not valid"}]}]``. Measured live on 2026-12-29:

    WorldBank_get_indicator(country='XYZ', indicator='SP.POP.TOTL', date='2018')
    -> {"status": "success", "data": [{"message": [...]}], "count": 1}
    WorldBank_get_country(country='XYZ')
    -> {"status": "success", "data": [{"message": [...]}], "count": 1}

so a mistyped ISO code, or alpha-2 passed where the service wanted something
else, came back as one successful row. The same body is returned for an
unknown indicator code, which is how a whole panel can be requested against an
indicator that does not exist and reported as a success.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.base_rest_tool import BaseRESTTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src/tooluniverse/data"
INVALID_VALUE = [
    {
        "message": [
            {
                "id": "120",
                "key": "Invalid value",
                "value": "The provided parameter value is not valid",
            }
        ]
    }
]


def _config(filename, name):
    configs = json.loads((DATA / filename).read_text())
    return next(c for c in configs if c["name"] == name)


class _FakeResponse:
    def __init__(self, payload, url):
        self.status_code = 200
        self._payload = payload
        self.text = json.dumps(payload)
        self.headers = {"content-type": "application/json"}
        self.url = url

    def json(self):
        return self._payload


def _run(config, arguments, payload):
    tool = BaseRESTTool(config)
    import tooluniverse.base_rest_tool as mod

    original = mod.request_with_retry
    mod.request_with_retry = lambda session, method, url, **kw: _FakeResponse(
        payload, url
    )
    try:
        return tool.run(dict(arguments))
    finally:
        mod.request_with_retry = original


def test_an_unknown_country_code_is_an_error_not_one_row():
    """An unknown country code is an error, not one successful row."""
    result = _run(
        _config("worldbank_tools.json", "WorldBank_get_indicator"),
        {"country": "XYZ", "indicator": "SP.POP.TOTL", "date": "2018"},
        INVALID_VALUE,
    )
    assert result["status"] == "error"
    assert "Invalid value" in result["error"]
    assert result.get("count") != 1


def test_an_unknown_indicator_code_is_an_error():
    """An unknown indicator code is an error."""
    result = _run(
        _config("worldbank_tools.json", "WorldBank_get_indicator"),
        {"country": "USA", "indicator": "NOT.A.REAL.INDICATOR"},
        INVALID_VALUE,
    )
    assert result["status"] == "error"
    assert "The provided parameter value is not valid" in result["error"]


def test_country_metadata_for_an_unknown_code_is_an_error():
    """WorldBank_get_country refuses an unknown code too."""
    result = _run(
        _config("worldbank_tools.json", "WorldBank_get_country"),
        {"country": "XYZ"},
        INVALID_VALUE,
    )
    assert result["status"] == "error"
    assert "Invalid value" in result["error"]


def test_a_real_answer_is_still_a_success():
    """A real answer is untouched: data[0] holds the paging envelope, not a message."""
    payload = [
        {"page": 1, "pages": 1, "per_page": 1000, "total": 1},
        [
            {
                "indicator": {"id": "SP.POP.TOTL", "value": "Population, total"},
                "country": {"id": "US", "value": "United States"},
                "countryiso3code": "USA",
                "date": "2018",
                "value": 328529577,
            }
        ],
    ]
    result = _run(
        _config("worldbank_tools.json", "WorldBank_get_indicator"),
        {"country": "USA", "indicator": "SP.POP.TOTL", "date": "2018"},
        payload,
    )
    assert result["status"] == "success"
    assert result["count"] == 1
    assert result["total_available"] == 1


def test_the_body_failure_check_stays_opt_in():
    """A tool without fields.declared_failure_path is unaffected."""
    config = {
        "name": "StubTool",
        "type": "BaseRESTTool",
        "parameter": {"type": "object", "properties": {}},
        "fields": {"endpoint": "https://example.invalid/api"},
    }
    result = _run(config, {}, INVALID_VALUE)
    assert result["status"] == "success"
    assert result["data"] == INVALID_VALUE
