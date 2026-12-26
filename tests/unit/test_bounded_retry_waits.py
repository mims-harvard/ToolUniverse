"""A service that says ``Retry-After: 3600`` must not hold a tool call for hours."""

import importlib
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import patch

import pytest
import requests

pytestmark = pytest.mark.unit

HOUR = "3600"


def in_an_hour():
    return format_datetime(datetime.now(timezone.utc) + timedelta(hours=1), usegmt=True)


@pytest.fixture
def busy_service():
    """A local service that is always busy; ``state`` holds its header and counts calls."""
    state = {"header": HOUR, "calls": 0}

    class Busy(BaseHTTPRequestHandler):
        def do_GET(self):
            state["calls"] += 1
            self.send_response(429)
            self.send_header("Retry-After", state["header"])
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Busy)
    Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()


def session_of(module, cls):
    loaded = importlib.import_module(f"tooluniverse.{module}")
    if cls is None:
        return loaded._session()
    return getattr(loaded, cls)({"name": "x", "parameter": {}, "fields": {}}).session


SESSIONS = [
    ("phibase_tool", None),
    ("cellmarker_tool", None),
    ("sider_tool", "SiderTool"),
    ("iptmnet_tool", "iPTMnetTool"),
    ("enrichr_ext_tool", "EnrichrExtTool"),
    ("uspto_tool", "USPTOOpenDataPortalTool"),
]


@pytest.mark.parametrize("module, cls", SESSIONS)
@pytest.mark.parametrize("header", [HOUR, "date"])
def test_a_session_waits_30_seconds_at_most(busy_service, module, cls, header):
    busy_service["header"] = in_an_hour() if header == "date" else header
    session = session_of(module, cls)
    session.mount("http://", session.get_adapter("https://example.org"))
    with patch("time.sleep") as sleep:
        try:
            session.get(busy_service["url"], timeout=5)
        except requests.exceptions.RetryError:
            pass
    waits = [call.args[0] for call in sleep.call_args_list]
    assert busy_service["calls"] == 4
    assert len(waits) == 3 and max(waits) <= 30


@pytest.mark.parametrize("header", [HOUR, "date"])
def test_clinvar_waits_30_seconds_at_most_and_reads_a_date(busy_service, header):
    from tooluniverse import clinvar_tool

    busy_service["header"] = in_an_hour() if header == "date" else header
    tool = clinvar_tool.ClinVarRESTTool({"name": "x", "parameter": {}})
    tool.base_url = busy_service["url"]
    with (
        patch.object(clinvar_tool.time, "sleep") as sleep,
        patch.object(clinvar_tool, "wait_for_ncbi"),
    ):
        answer = tool._make_request("/esearch.fcgi")
    waits = [call.args[0] for call in sleep.call_args_list if call.args[0] > 1]
    assert "Rate limited" in answer["error"]
    assert len(waits) == 3 and max(waits) <= 30


@pytest.mark.parametrize(
    "header, expected",
    [("7", 7), ("0", 0), ("-5", 0), (None, 2), ("", 2), ("soon", 2), (HOUR, 30)],
)
def test_the_header_is_read_or_the_default_is_used(header, expected):
    from tooluniverse.bounded_retry import retry_after_seconds

    assert retry_after_seconds(header, 2) == expected
