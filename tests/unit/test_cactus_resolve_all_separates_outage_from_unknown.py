"""resolve_all read every NCI CACTUS outage as "identifier not recognized".

The single-representation path learned to read the resolver's own
"Page not found (404)" page, which it serves under HTTP 500 for a name it does
not know. resolve_all, which makes one request per representation, did not: it
counted every non-200 as "no value", so six failed requests produced
"Could not resolve 'aspirin' - identifier not recognized", and a partly failed
answer returned nulls that a caller reads as "this compound has no CAS number".

A failure that is not the not-found page is now reported as a retryable service
error when nothing resolved, and as metadata.incomplete with
metadata.failed_representations when only some requests failed.

Bodies recorded from cactus.nci.nih.gov on 2026-12-28.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.nci_cactus_tool import NCICACTUSTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"
NOT_FOUND_PAGE = "<h1>Page not found (404)</h1>"


def _config():
    tools = json.loads((DATA / "nci_cactus_tools.json").read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == "NCICACTUS_resolve")


def _response(status_code, text):
    response = MagicMock(status_code=status_code, text=text)
    response.raise_for_status.return_value = None
    return response


def _run(arguments, responses):
    queue = list(responses)
    with patch(
        "tooluniverse.nci_cactus_tool.requests.get",
        side_effect=lambda *a, **k: queue.pop(0),
    ):
        return NCICACTUSTool(_config()).run(arguments)


def test_an_unknown_name_is_still_reported_as_not_recognized():
    result = _run(
        {"identifier": "zzzznotachemicalzzzz", "resolve_all": True},
        [_response(500, NOT_FOUND_PAGE)] * 6,
    )
    assert result["status"] == "error"
    assert "not recognized" in result["error"]
    assert result["retryable"] is False


def test_a_dead_resolver_is_not_called_an_unknown_name():
    result = _run(
        {"identifier": "aspirin", "resolve_all": True},
        [_response(503, "<h1>Service Unavailable</h1>")] * 6,
    )
    assert result["status"] == "error"
    assert "not recognized" not in result["error"]
    assert "HTTP 503" in result["error"]
    assert result["retryable"] is True


def test_a_connection_failure_is_reported_as_a_failure_too():
    def boom(*args, **kwargs):
        raise OSError("connection reset")

    with patch("tooluniverse.nci_cactus_tool.requests.get", side_effect=boom):
        result = NCICACTUSTool(_config()).run(
            {"identifier": "aspirin", "resolve_all": True}
        )
    assert result["status"] == "error"
    assert result["retryable"] is True
    assert "connection reset" in result["error"]


def test_a_part_failed_answer_says_which_requests_failed():
    responses = [
        _response(200, "CC(=O)Oc1ccccc1C(O)=O"),  # smiles
        _response(503, "<h1>Service Unavailable</h1>"),  # iupac_name
        _response(200, "C9H8O4"),  # formula
        _response(200, "180.1574"),  # mw
        _response(200, "BSYNRYMUTXBXSQ-UHFFFAOYSA-N"),  # stdinchikey
        _response(500, NOT_FOUND_PAGE),  # cas: the resolver has none
    ]
    result = _run({"identifier": "aspirin", "resolve_all": True}, responses)
    assert result["status"] == "success"
    assert result["data"]["smiles"] == "CC(=O)Oc1ccccc1C(O)=O"
    assert result["data"]["iupac_name"] is None
    assert result["data"]["cas"] is None
    assert result["metadata"]["incomplete"] is True
    # Only the real failure is listed; the resolver's not-found page is a
    # genuine "no value for this representation", not a failed request.
    assert result["metadata"]["failed_representations"] == ["iupac_name: HTTP 503"]


def test_a_fully_answered_call_claims_nothing_is_missing():
    responses = [
        _response(200, "CC(=O)Oc1ccccc1C(O)=O"),
        _response(200, "2-acetyloxybenzoic acid"),
        _response(200, "C9H8O4"),
        _response(200, "180.1574"),
        _response(200, "BSYNRYMUTXBXSQ-UHFFFAOYSA-N"),
        _response(200, "50-78-2"),
    ]
    result = _run({"identifier": "aspirin", "resolve_all": True}, responses)
    assert result["status"] == "success"
    assert "incomplete" not in result["metadata"]
    assert "failed_representations" not in result["metadata"]
    assert result["metadata"]["representations_requested"] == [
        "smiles",
        "iupac_name",
        "formula",
        "mw",
        "stdinchikey",
        "cas",
    ]


def test_the_description_warns_that_a_null_can_mean_unknown():
    description = _config()["description"]
    assert "metadata.incomplete" in description
    assert "metadata.failed_representations" in description
