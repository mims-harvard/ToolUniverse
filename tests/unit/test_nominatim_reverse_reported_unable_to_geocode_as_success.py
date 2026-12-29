"""Nominatim's "Unable to geocode" refusal was returned as a successful answer.

`Nominatim_reverse_geocode` for a point Nominatim cannot resolve -- the Gulf of
Guinea at 0,0, or a latitude outside -90..90 -- is answered HTTP 200 with
``{"error": "Unable to geocode"}``. The wrapper read only the HTTP status, so
the caller got

    {"status": "success", "data": {"error": "Unable to geocode"}}

Confirmed live 2026-12-29: both lat=0&lon=0 and lat=200&lon=0 return 200 with
that body. BaseRESTTool can already report a refusal carried somewhere other
than a top-level `status`, via fields.declared_failure_path; Nominatim had not
opted in.
"""

import json
from pathlib import Path

import tooluniverse
from tooluniverse.base_rest_tool import BaseRESTTool

DATA_DIR = Path(tooluniverse.__file__).parent / "data"
CONFIGS = {
    c["name"]: c
    for c in json.loads((DATA_DIR / "nominatim_tools.json").read_text())
}


class _Response:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200
        self.headers = {"content-type": "application/json"}
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def test_unable_to_geocode_is_reported_as_an_error():
    tool = BaseRESTTool(CONFIGS["Nominatim_reverse_geocode"])
    result = tool._process_response(
        _Response({"error": "Unable to geocode"}),
        "https://nominatim.openstreetmap.org/reverse",
    )
    assert result["status"] == "error"
    assert "Unable to geocode" in result["error"]


def test_a_real_place_is_still_a_success():
    tool = BaseRESTTool(CONFIGS["Nominatim_reverse_geocode"])
    payload = {"place_id": 431770054, "display_name": "Tour Eiffel, Paris"}
    result = tool._process_response(
        _Response(payload), "https://nominatim.openstreetmap.org/reverse"
    )
    assert result["status"] == "success"
    assert result["data"] == payload


def test_forward_geocode_reports_its_own_refusals_too():
    tool = BaseRESTTool(CONFIGS["Nominatim_geocode"])
    result = tool._process_response(
        _Response({"error": {"code": 400, "message": "Bad Request"}}),
        "https://nominatim.openstreetmap.org/search",
    )
    assert result["status"] == "error"


def test_an_empty_forward_search_is_not_an_error():
    """No match is a real answer: Nominatim returns an empty list for it."""
    tool = BaseRESTTool(CONFIGS["Nominatim_geocode"])
    result = tool._process_response(
        _Response([]), "https://nominatim.openstreetmap.org/search"
    )
    assert result["status"] == "success"
    assert result["count"] == 0
