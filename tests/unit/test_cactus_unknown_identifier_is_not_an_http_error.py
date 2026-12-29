"""NCICACTUS_resolve reported "HTTP 500" where the resolver meant "not recognized".

The CACTUS resolver never answers 404 for an identifier it cannot resolve: it
answers HTTP 500 and puts Django's own 404 page in the body. Measured live --
``GET /chemical/structure/zzzqqqnotacompound/smiles`` answers HTTP 500 with
``<h1>Page not found (404)</h1>``, and the single-representation path turned that
into ``{"status": "error", "error": "NCI CACTUS HTTP 500"}``. The same file's
resolve_all path already answered "identifier not recognized".

Only the body tells an unknown identifier apart from an outage, so a 5xx without
that page has to stay a retryable server error.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.nci_cactus_tool import NCICACTUSTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"

NOT_FOUND_BODY = "<h1>Page not found (404)</h1>\n"
OUTAGE_BODY = "<html><body><h1>503 Service Unavailable</h1></body></html>"


def _config():
    tools = json.loads((DATA / "nci_cactus_tools.json").read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == "NCICACTUS_resolve")


def _response(status_code, text):
    response = MagicMock(status_code=status_code, text=text)
    response.headers = {"content-type": "text/html; charset=utf-8"}
    if status_code >= 400:
        error = requests.exceptions.HTTPError(response=response)
        response.raise_for_status.side_effect = error
    else:
        response.raise_for_status.return_value = None
    return response


def _run(arguments, response):
    tool = NCICACTUSTool(_config())
    with patch("tooluniverse.nci_cactus_tool.requests.get", return_value=response):
        return tool.run(arguments)


def test_the_resolvers_404_page_behind_a_500_reads_as_not_recognized():
    result = _run({"identifier": "zzzqqqnotacompound"}, _response(500, NOT_FOUND_BODY))
    assert result["status"] == "error"
    assert (
        result["error"]
        == "Could not resolve 'zzzqqqnotacompound' — identifier not recognized"
    )
    assert result["retryable"] is False


def test_the_wording_matches_the_resolve_all_path_for_the_same_identifier():
    single = _run({"identifier": "notarealchemical123"}, _response(500, NOT_FOUND_BODY))
    tool = NCICACTUSTool(_config())
    with patch(
        "tooluniverse.nci_cactus_tool.requests.get",
        return_value=_response(500, NOT_FOUND_BODY),
    ):
        multiple = tool.run({"identifier": "notarealchemical123", "resolve_all": True})
    assert single["error"] == multiple["error"]


def test_a_real_outage_is_still_a_retryable_server_error():
    result = _run({"identifier": "aspirin"}, _response(503, OUTAGE_BODY))
    assert result["status"] == "error"
    assert result["error"] == "NCI CACTUS HTTP 503"
    assert result["retryable"] is True


def test_a_500_that_is_not_the_not_found_page_is_not_reported_as_unknown():
    result = _run({"identifier": "aspirin"}, _response(500, "Internal Server Error"))
    assert result["error"] == "NCI CACTUS HTTP 500"
    assert "not recognized" not in result["error"]


def test_a_resolved_identifier_is_untouched():
    result = _run({"identifier": "aspirin"}, _response(200, "CC(=O)Oc1ccccc1C(O)=O\n"))
    assert result["status"] == "success"
    assert result["data"]["result"] == "CC(=O)Oc1ccccc1C(O)=O"
