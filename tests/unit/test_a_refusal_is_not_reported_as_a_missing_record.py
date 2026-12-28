"""Messages that told the caller to look in the wrong place.

The weekly tool health check (run 52238880971, 2026-12-28) reported failures
whose messages named a status code or a raw exception and nothing else. Four
of them were not merely terse: they stated something that is not true, and
each one sends the reader to check their own query, their own network or their
own identifier when the service is what went wrong.

* The InterPro API answered 404 for ``entry/interpro/IPR000719`` and
  ``entry/prosite?search=kinase``; both answered 200 in under a second from
  another network minutes later. Six families turned that into
  "Not found: zinc finger" -- a statement about zinc fingers.
* pharmacodb.ca and synergxdb.ca both serve a page titled "Under Maintenance"
  on every path. SYNERGxDB reported it as a JSON parse error and PharmacoDB as
  "HTTP 404", which reads as a wrong path.
* fda.gov redirects a refused address to an abuse-detection page that does not
  exist, so the request ends in a 404 for a URL nobody asked for.
* MeSH reported a dead service as "Check network connectivity".
"""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.http_utils import (
    fda_abuse_detection,
    maintenance_page,
)
from tooluniverse.interpro_api import not_found_message

pytestmark = pytest.mark.unit


def _html(status, body, url="https://example.org/x"):
    response = MagicMock()
    response.status_code = status
    response.text = body
    response.url = url
    response.history = []
    response.headers = {"content-type": "text/html; charset=UTF-8"}
    return response


# --- InterPro: a 404 on a search is not an empty result -------------------


def test_a_404_on_an_interpro_search_says_nothing_about_the_query():
    message = not_found_message(
        "https://www.ebi.ac.uk/interpro/api/entry/prosite?search=kinase&page_size=5",
        "kinase",
        "PROSITE/InterPro",
    )
    assert "says nothing about kinase" in message
    # And it must not claim the thing was not found.
    assert "not found" not in message.lower()


def test_a_404_on_an_interpro_record_is_not_proof_the_record_is_absent():
    message = not_found_message(
        "https://www.ebi.ac.uk/interpro/api/entry/interpro/IPR000719", "IPR000719"
    )
    assert "IPR000719" in message
    assert "shedding load" in message
    assert "not proof" in message


@pytest.mark.parametrize(
    "module, tool_class, config, arguments, needle",
    [
        (
            "tooluniverse.pfam_tool",
            "PfamTool",
            {"name": "x", "fields": {"endpoint": "search_families"}},
            {"query": "zinc finger"},
            "says nothing about zinc finger",
        ),
        (
            "tooluniverse.interpro_entry_tool",
            "InterProEntryTool",
            {"name": "x", "fields": {"endpoint": "search_entries"}},
            {"query": "zinc finger"},
            "says nothing about zinc finger",
        ),
    ],
)
def test_the_search_tools_pass_the_reason_through(
    module, tool_class, config, arguments, needle
):
    import importlib

    mod = importlib.import_module(module)
    response = _html(
        404, "", "https://www.ebi.ac.uk/interpro/api/entry/pfam?search=zinc+finger"
    )
    error = requests.exceptions.HTTPError(response=response)
    with patch.object(mod.requests, "get", side_effect=error):
        out = getattr(mod, tool_class)(config).run(arguments)
    assert out["status"] == "error"
    assert needle in out["error"]
    assert out.get("retriable") is True


# --- a maintenance notice served in place of the data ----------------------


def test_a_maintenance_page_is_named_as_one():
    notice = maintenance_page(
        _html(200, "<html><head><title>Under Maintenance</title></head></html>")
    )
    assert notice is not None
    assert "maintenance" in notice
    assert "query is not wrong" in notice


def test_a_json_answer_mentioning_maintenance_is_not_a_maintenance_page():
    response = MagicMock()
    response.status_code = 200
    response.text = '{"note": "under maintenance window last month"}'
    response.headers = {"content-type": "application/json"}
    assert maintenance_page(response) is None


def test_synergxdb_reports_the_maintenance_page_not_a_parse_error():
    from tooluniverse.synergxdb_tool import SYNERGxDBTool

    tool = SYNERGxDBTool({"name": "x"})
    page = _html(200, "<html><title>Under Maintenance</title></html>")
    with patch.object(tool.session, "get", return_value=page):
        out = tool.run({"operation": "list_drugs"})
    assert out["status"] == "error"
    assert "maintenance" in out["error"]
    assert "Expecting value" not in out["error"]


def test_pharmacodb_404_names_the_endpoint_and_not_the_query():
    from tooluniverse import pharmacodb_tool

    response = MagicMock()
    response.status_code = 404
    response.text = "<html><title>Page not found</title></html>"
    response.headers = {"content-type": "text/html"}
    response.url = "https://pharmacodb.ca/graphql"
    response.history = []
    with patch.object(pharmacodb_tool.requests, "post", return_value=response):
        out = pharmacodb_tool._execute_graphql("{ datasets { id } }")
    assert out["ok"] is False
    assert "not serving its API" in out["error"]
    assert "empty list" in out["error"]
    assert out.get("retriable") is True


# --- fda.gov refusing an address ------------------------------------------


def test_the_fda_abuse_page_is_not_reported_as_a_missing_page():
    response = MagicMock()
    response.status_code = 404
    response.url = "https://www.fda.gov/apology_objects/abuse-detection-apology.html"
    response.history = []
    error = requests.exceptions.HTTPError(
        "404 Client Error: Not Found for url: "
        "https://www.fda.gov/apology_objects/abuse-detection-apology.html",
        response=response,
    )
    refused = fda_abuse_detection(error)
    assert refused is not None
    assert "turned this request away" in refused
    assert "query is not wrong" in refused


def test_an_ordinary_fda_error_is_not_mistaken_for_a_refusal():
    response = MagicMock()
    response.status_code = 500
    response.url = "https://www.fda.gov/media/12345/download"
    response.history = []
    error = requests.exceptions.HTTPError("500 Server Error", response=response)
    assert fda_abuse_detection(error) is None


def test_the_purple_book_passes_the_refusal_through():
    from tooluniverse import fda_purple_book_tool

    response = MagicMock()
    response.status_code = 404
    response.url = "https://www.fda.gov/apology_objects/abuse-detection-apology.html"
    response.history = []
    error = requests.exceptions.HTTPError(
        "404 Client Error: Not Found for url: "
        "https://www.fda.gov/apology_objects/abuse-detection-apology.html",
        response=response,
    )
    with patch.object(fda_purple_book_tool.requests, "get", side_effect=error):
        url, message = fda_purple_book_tool._find_latest_csv_url(10)
    assert url is None
    assert "turned this request away" in message


# --- MeSH: a dead service is not the caller's network ----------------------


def test_mesh_names_the_host_without_declaring_the_service_dead():
    """What a ConnectionError licenses and nothing more.

    The first version of this message said the service was down and that
    nothing could be read until it was back. On 2026-12-28 id.nlm.nih.gov
    answered nothing for several hours and then answered a SPARQL query in
    0.09 s with no change here -- and all six MeSH examples passed -- so that
    sentence would have been false by the afternoon. The host that did not
    answer is the fact; which side of the wire is at fault is not.
    """
    from tooluniverse import mesh_tool

    with patch.object(
        mesh_tool.requests, "get", side_effect=requests.exceptions.ConnectionError()
    ):
        out = mesh_tool.MeSHTool(
            {"name": "x", "fields": {"endpoint": "search_descriptors"}}
        ).run({"query": "diabetes"})
    assert out["status"] == "error"
    assert "Check network connectivity" not in out["error"]
    assert "id.nlm.nih.gov" in out["error"]
    assert "the term may well exist" in out["error"]
    # Both causes are offered and neither is asserted.
    assert "host is down" in out["error"] and "unreachable from here" in out["error"]
    assert out.get("retriable") is True
