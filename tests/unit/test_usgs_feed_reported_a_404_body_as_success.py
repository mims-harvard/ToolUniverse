"""A body that is only "404 File Not Found" came back as a successful answer.

The USGS earthquake summary feeds live at fixed addresses
(<magnitude>_<period>.geojson). An address outside that set is answered with
HTTP 200, content-type text/plain and the body "404 File Not Found" -- so the
wrapper, which only looks at the HTTP status, returned

    {"status": "success", "data": "404 File Not Found"}

for USGS_get_earthquake_feed(magnitude="4.5", period="yearrr"). Confirmed live
2026-12-29: `curl -o /dev/null -w "%{http_code}"` on
.../summary/4.5_yearrr.geojson prints 200.

Two repairs, both tested here: the feed's five magnitudes and four periods are
declared as enums, and BaseRESTTool now reads a bare HTTP status line in a
response body as the refusal it is.
"""

import json
from pathlib import Path

import tooluniverse
from tooluniverse.base_rest_tool import BaseRESTTool

DATA_DIR = Path(tooluniverse.__file__).parent / "data"


class _Response:
    def __init__(self, text, status_code=200, content_type="text/plain"):
        self.text = text
        self.status_code = status_code
        self.headers = {"content-type": content_type}

    def json(self):
        raise ValueError("not json")


def _tool():
    return BaseRESTTool(
        {
            "name": "USGS_get_earthquake_feed",
            "type": "BaseRESTTool",
            "fields": {
                "endpoint": "https://earthquake.usgs.gov/earthquakes/feed/v1.0/"
                "summary/{magnitude}_{period}.geojson"
            },
            "parameter": {"type": "object", "properties": {}},
        }
    )


URL = (
    "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_yearrr.geojson"
)


def test_a_404_text_body_under_http_200_is_an_error():
    result = _tool()._process_response(_Response("404 File Not Found"), URL)
    assert result["status"] == "error"
    assert "404 File Not Found" in result["error"]


def test_a_status_line_body_is_an_error_whatever_the_wording():
    for body in (
        "404 Not Found",
        "HTTP/1.1 503 Service Unavailable",
        "500 Internal Server Error",
    ):
        result = _tool()._process_response(_Response(body), URL)
        assert result["status"] == "error", body


def test_an_ordinary_plain_text_body_is_still_returned():
    """Only a bare status line is a refusal; real text payloads are data."""
    for body in (
        ">seq1\nACGT",
        "@article{smith2020, title={404 File Not Found}}",
        "4.5",
    ):
        result = _tool()._process_response(_Response(body), URL)
        assert result["status"] == "success", body
        assert result["data"] == body


def test_the_feed_declares_the_addresses_usgs_actually_serves():
    configs = json.loads((DATA_DIR / "usgs_earthquake_tools.json").read_text())
    feed = [c for c in configs if c["name"] == "USGS_get_earthquake_feed"][0]
    props = feed["parameter"]["properties"]
    assert props["period"]["enum"] == ["hour", "day", "week", "month"]
    assert props["magnitude"]["enum"] == [
        "significant",
        "4.5",
        "2.5",
        "1.0",
        "all",
    ]
