"""Expression Atlas's own HTTP 500 is retried, and then named for what it is.

Measured on 2026-12-28 from one machine, 45 attempts 15 s apart over 15.5
minutes: every path under https://www.ebi.ac.uk/gxa/json/ answered HTTP 500 for
four attempts in five, in the same windows for all of them, while the Single
Cell Expression Atlas under /gxa/sc/json/ answered 200 every time and the
Expression Atlas web pages answered 200 throughout. One request was sent and the
caller was told only "Expression Atlas API HTTP error: 500", which reads as a
broken tool or a missing gene rather than as an upstream outage.
"""

import requests

import pytest

from tooluniverse.expression_atlas_tool import ATTEMPTS, ExpressionAtlasTool
from tooluniverse.gxa_tool import GxATool
from tooluniverse.http_utils import SERVER_ERROR_WAITS, get_through_server_errors

pytestmark = pytest.mark.unit


class _Response:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = {"Content-Type": "application/json"}
        self.text = ""

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(
                f"{self.status_code} Server Error", response=self
            )

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("tooluniverse.http_utils.time.sleep", lambda seconds: None)


def _answers(*codes, payload=None):
    sent = []

    def get(url, **kwargs):
        sent.append(url)
        code = codes[min(len(sent), len(codes)) - 1]
        return _Response(code, payload if code < 400 else None)

    return get, sent


def test_a_server_error_is_sent_again():
    get, sent = _answers(500, 500, 200, payload={"experiments": []})
    response = get_through_server_errors(get, "https://example.invalid/x")
    assert response.status_code == 200
    assert len(sent) == 3


def test_a_request_error_is_not_sent_again():
    get, sent = _answers(404)
    assert (
        get_through_server_errors(get, "https://example.invalid/x").status_code == 404
    )
    assert len(sent) == 1


def test_it_gives_up_and_hands_the_server_error_back():
    get, sent = _answers(500)
    assert (
        get_through_server_errors(get, "https://example.invalid/x").status_code == 500
    )
    assert len(sent) == len(SERVER_ERROR_WAITS) + 1 == ATTEMPTS


@pytest.mark.parametrize(
    "tool, arguments",
    [
        (
            lambda: ExpressionAtlasTool(
                {
                    "name": "ExpressionAtlas_get_baseline",
                    "fields": {"operation": "get_baseline_expression"},
                }
            ),
            {"gene": "TP53", "species": "homo sapiens"},
        ),
        (
            lambda: ExpressionAtlasTool(
                {
                    "name": "ExpressionAtlas_get_experiment",
                    "fields": {"operation": "get_experiment"},
                }
            ),
            {"accession": "E-MTAB-2836"},
        ),
        (
            lambda: GxATool(
                {
                    "name": "GxA_list_experiments",
                    "fields": {"endpoint": "list_experiments"},
                }
            ),
            {"species": "Homo sapiens", "limit": 5},
        ),
    ],
)
def test_the_caller_is_told_whose_fault_a_500_is(monkeypatch, tool, arguments):
    get, sent = _answers(500)
    for module in ("expression_atlas_tool", "gxa_tool"):
        monkeypatch.setattr(f"tooluniverse.{module}.requests.get", get)
    monkeypatch.setattr("tooluniverse.expression_atlas_tool._ROWS", {})
    answer = tool().run(arguments)
    assert answer["status"] == "error"
    assert "HTTP 500" in answer["error"]
    assert "not in the request" in answer["error"]
    assert "fault in EBI's Expression Atlas service" in answer["error"]
    assert "SCXA_* tools" in answer["error"]
    assert "a few minutes later" in answer["error"]
    # The baseline search also starts the experiment catalogue downloading, in
    # its own thread and against the same failing service; count the attempts
    # on the path whose failure this answer reports.
    reported = [url for url in sent if not url.endswith("/json/experiments")] or sent
    assert len(reported) == ATTEMPTS, "the 500 was sent again before being reported"
