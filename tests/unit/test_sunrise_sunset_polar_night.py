"""Polar night is not a sunrise at the start of 1970.

SunriseSunset_get_times used the provider's v1 endpoint. For a place inside
the polar circle v1 reports the epoch for an event that does not happen, with
status OK -- measured live 2026-12-28 for lat 78.22, lng 15.65 on 2026-12-21
(Svalbard):

    v1  sunrise "1970-01-01T00:00:00+00:00", sunset likewise, status "OK"
    v2  sunrise null, sunset null, sun_status "polar_night", day_length 0

v1 also reads an unknown `tzid` as UTC and answers as though no zone had been
asked for, where v2 refuses it with HTTP 400 invalid_tz. (An out-of-range
latitude is refused by both: v1 answers 400 {"status": "INVALID_REQUEST"} for
lat=140.7, checked 2026-12-28, so only the time zone and the epoch times
differ.)
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from tooluniverse.base_rest_tool import BaseRESTTool

pytestmark = pytest.mark.unit

_CONFIG_PATH = (
    Path(__file__).resolve().parents[2]
    / "src/tooluniverse/data/sunrise_sunset_tools.json"
)


def _config():
    return json.loads(_CONFIG_PATH.read_text())[0]


# A trimmed copy of the real v2 reply for Svalbard on 2026-12-21.
_POLAR_NIGHT = {
    "date": "2026-12-21",
    "tzid": "UTC",
    "utc_offset": "+00:00",
    "lat": 78.22,
    "lng": 15.65,
    "sunrise": None,
    "sunset": None,
    "solar_noon": "2026-12-21T10:55:27+00:00",
    "day_length": 0,
    "sun_status": "polar_night",
    "civil_twilight_begin": None,
    "civil_twilight_end": None,
    "nautical_twilight_begin": "2026-12-21T09:57:58+00:00",
    "nautical_twilight_end": "2026-12-21T11:52:55+00:00",
    "solar_position": {"solar_noon_altitude": -11.66, "sunrise_azimuth": None},
    "moon_phase": "Waxing Gibbous",
}


def _response(payload, status_code=200):
    response = Mock()
    response.status_code = status_code
    response.json.return_value = payload
    response.text = json.dumps(payload)
    response.headers = {"content-type": "application/json"}
    return response


def test_polar_night_reports_no_sunrise_rather_than_the_epoch():
    tool = BaseRESTTool(_config())
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry",
        return_value=_response(_POLAR_NIGHT),
    ) as request:
        result = tool.run({"lat": 78.22, "lng": 15.65, "date": "2026-12-21"})

    assert request.call_args.args[2].endswith("/v2"), (
        "v1 is still being asked, and it answers polar night with 1970 times"
    )
    data = result["data"]
    assert data["sunrise"] is None and data["sunset"] is None
    assert data["sun_status"] == "polar_night"
    assert "1970" not in json.dumps(data)


def test_times_are_utc_unless_a_zone_is_asked_for():
    tool = BaseRESTTool(_config())
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry",
        return_value=_response(_POLAR_NIGHT),
    ) as request:
        tool.run({"lat": 78.22, "lng": 15.65})
        assert request.call_args.kwargs["params"]["tz"] == "UTC"
        tool.run({"lat": 78.22, "lng": 15.65, "tz": "Arctic/Longyearbyen"})
        assert request.call_args.kwargs["params"]["tz"] == "Arctic/Longyearbyen"


def test_an_unknown_time_zone_is_refused_not_read_as_utc():
    tool = BaseRESTTool(_config())
    refusal = {
        "error": "invalid_tz",
        "message": "Unknown tz 'America/Nowhere'. Use IANA identifiers like "
        "'America/Los_Angeles'.",
        "docs": "https://sunrise-sunset.org/api#tz",
    }
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry",
        return_value=_response(refusal, status_code=400),
    ):
        result = tool.run({"lat": 40.7, "lng": -74, "tz": "America/Nowhere"})
    assert result["status"] == "error"
    assert "invalid_tz" in result["detail"]


def test_the_polar_night_reply_matches_the_declared_schema():
    from jsonschema import validate

    validate(instance=_POLAR_NIGHT, schema=_config()["return_schema"])
