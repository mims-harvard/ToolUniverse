"""Two refusals that named a parse failure instead of what actually happened.

**ConoServer.** The bulk export is downloaded and gunzipped. A browser check
is served *in place of* the file with a 2xx status, so `raise_for_status()`
lets it through and `gzip.decompress` is the first thing to notice. Measured
2026-11-28: `conoserver.org/download/conoserver_protein.xml.gz` answers HTTP
202 with 204 bytes of Sucuri sgcaptcha HTML -- a bare meta refresh to
`/.well-known/sgcaptcha/?r=...`, with no title and no body text -- and all five
ConoServer tools reported

    Failed to load ConoServer data: Not a gzipped file (b'<h')

which reads as a corrupt download. `bot_challenge` already names this class for
Cloudflare, Anubis (dblp) and self-written interstitials (GSA); sgcaptcha is a
fourth vendor, and the only thing available to match is the path, since the
page has no sentence in it.

**PomBase.** PomBase now answers every path under
`/api/v1/dataset/latest/data` with its single-page web app: measured
2026-11-28, the gene, gene_summaries and dataset paths each return HTTP 200 and
the same 17832 bytes of `<!doctype html><html data-beasties-container>` as the
site root. All nine PomBase tools reported

    Unexpected error querying PomBase: Expecting value: line 1 column 1 (char 0)

-- the json module's position in a string the caller never sees, and nothing
about the API being gone. Five candidate paths were tried on that date and none
returned JSON, so nothing here guesses a replacement: the refusal reports the
status, the content, the size and the URL, and says the record is not
necessarily missing.

Negative controls (2026-11-28): removing the sgcaptcha markers fails
`test_an_sgcaptcha_interstitial_is_named_as_a_wall`; restoring `response.json()`
at the PomBase call sites fails the two PomBase tests.
"""

import pytest
import requests

from tooluniverse.http_utils import bot_challenge
from tooluniverse.pombase_tool import _decoded, _PomBaseNotJSON

pytestmark = pytest.mark.unit

SGCAPTCHA = (
    '<html><head><link rel="icon" href="data:;"><meta http-equiv="refresh" '
    'content="0;/.well-known/sgcaptcha/?r=%2F&y=ipc:203.0.113.7:1795896166.222">'
    "</meta></head></html>"
)
POMBASE_SPA = (
    "<!doctype html>\n<html data-beasties-container>\n<head>\n"
    '  <meta charset="utf-8">\n  <title>PomBase</title>\n  <base href="/">\n'
)


def _response(body, status=200, content_type="text/html", url="https://x/api"):
    response = requests.Response()
    response.status_code = status
    response._content = body.encode()
    response.headers["content-type"] = content_type
    response.url = url
    return response


def test_an_sgcaptcha_interstitial_is_named_as_a_wall():
    """204 bytes with no words in them; the path is the only marker."""
    named = bot_challenge(_response(SGCAPTCHA, status=202))
    assert named, "an sgcaptcha interstitial was not recognised"
    assert "browser/bot check" in named
    assert "HTTP 202" in named
    assert "does not mean the record is missing" in named


def test_the_export_itself_is_not_called_a_wall():
    """A real gzip body, and anything else that is simply data, must pass."""
    assert bot_challenge(_response("<entries><entry/></entries>")) is None
    assert (
        bot_challenge(_response('{"ok": true}', content_type="application/json"))
        is None
    )
    assert bot_challenge(None) is None


def test_pombase_says_html_arrived_where_json_was_documented():
    """The reply is described: status, kind, size, URL, and the first bytes."""
    with pytest.raises(_PomBaseNotJSON) as raised:
        _decoded(_response(POMBASE_SPA, url="https://www.pombase.org/api/v1/x"))
    message = str(raised.value)
    assert "web page (HTML) instead of JSON" in message
    assert "https://www.pombase.org/api/v1/x" in message
    assert "HTTP 200" in message
    assert str(len(POMBASE_SPA)) in message
    assert "not necessarily missing" in message
    assert "Expecting value" not in message, (
        "the json module's parse position is what this replaces"
    )


def test_a_non_html_body_that_is_not_json_is_described_by_its_type():
    """Not every non-JSON body is HTML; say which it was."""
    with pytest.raises(_PomBaseNotJSON) as raised:
        _decoded(_response("gene\tname\n", content_type="text/tab-separated-values"))
    assert "text/tab-separated-values body that is not JSON" in str(raised.value)


def test_valid_json_is_returned_untouched():
    """The guard must not stand between a healthy reply and its caller."""
    response = _response('{"genes": [1, 2]}', content_type="application/json")
    assert _decoded(response) == {"genes": [1, 2]}


def test_the_failure_is_a_value_error_so_the_tool_still_refuses_rather_than_raising():
    """run() catches ValueError, so this reaches the caller as a value."""
    assert issubclass(_PomBaseNotJSON, ValueError)
