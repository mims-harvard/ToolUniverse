"""Zenodo_search_records declared a page size Zenodo will not serve.

Both the config (``maximum: 200``, "Must be between 1 and 200.") and the tool's
own guard (``not 1 <= limit <= 200``) promised a 200-record page. Measured
against https://zenodo.org/api/records on 2026-12-28:

* ``size=25``  -> HTTP 200.
* ``size=26``  -> HTTP 400, ``{"field": "size", "messages": ["Page size cannot
  be greater than 25. Please use authenticated requests to increase the limit
  to 100."]}``
* ``size=100`` -> the same HTTP 400.

ToolUniverse sends no Zenodo credentials -- no Zenodo tool declares an auth
parameter and nothing in the tree reads a Zenodo token -- so 25 is the real
ceiling and the caller cannot raise it. Anything above 25 spent a request to
come back as an HTTP 400 that read like a service fault rather than a declared
limit that was never real.

The guards below pin the cap to 25, require the refusal to happen before the
request is sent, and require the message to name both the reason and the way on
(``page``).
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from tooluniverse import zenodo_tool
from tooluniverse.zenodo_tool import ZenodoRESTTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parents[2] / "src" / "tooluniverse" / "data" / "zenodo_tools.json"
)

# The page size Zenodo accepts from an anonymous request, measured live.
ZENODO_ANONYMOUS_PAGE_CAP = 25


def _config(name="Zenodo_search_records"):
    return next(c for c in json.loads(CONFIG_PATH.read_text()) if c["name"] == name)


def _response(ids):
    response = Mock()
    response.status_code = 200
    response.json.return_value = {
        "hits": {"hits": [{"id": i} for i in ids], "total": 77778},
        "links": {"next": "https://example.test/next"},
    }
    response.text = ""
    return response


def test_declared_maximum_is_the_service_cap():
    """The config may not promise a page Zenodo refuses to serve."""
    limit = _config()["parameter"]["properties"]["limit"]
    assert limit["maximum"] == ZENODO_ANONYMOUS_PAGE_CAP
    assert "25" in limit["description"]


def test_module_constant_matches_the_service_cap():
    assert (
        getattr(zenodo_tool, "SEARCH_PAGE_SIZE_MAX", None) == ZENODO_ANONYMOUS_PAGE_CAP
    )


@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_over_cap_limit_is_refused_before_the_request(mock_request):
    """26 must not reach Zenodo and come back as an HTTP 400."""
    result = ZenodoRESTTool(_config()).run({"query": "protein", "limit": 26})

    mock_request.assert_not_called()
    assert result["status"] == "error"
    assert result["parameter"] == "limit"
    message = result["error"]
    assert "25" in message
    # the reason, so the caller knows this is Zenodo's rule and not a bug
    assert "login" in message.lower() or "authenticat" in message.lower()
    # and the way on, which already works
    assert "page" in message.lower()


@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_cap_itself_is_still_served(mock_request):
    """25 is accepted and still forwarded as Zenodo's `size`."""
    mock_request.return_value = _response(range(25))
    result = ZenodoRESTTool(_config()).run({"query": "protein", "limit": 25})

    assert result["status"] == "success"
    assert mock_request.call_args.kwargs["params"]["size"] == 25
    assert result["metadata"]["limit"] == 25
    assert result["metadata"]["returned"] == 25
    assert result["metadata"]["next_page"] == 2


def test_licenses_tool_keeps_its_own_higher_cap():
    """Zenodo_list_licenses is not capped at 25; /vocabularies/licenses?size=100 answers 200."""
    limit = _config("Zenodo_list_licenses")["parameter"]["properties"]["limit"]
    assert limit["maximum"] == 100
