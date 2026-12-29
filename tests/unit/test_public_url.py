"""Tools that open an address given by the caller only reach the public internet."""

import http.server
import json
import socket
import threading
from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse import public_url
from tooluniverse.file_download_tool import (
    BinaryDownloadTool,
    FileDownloadTool,
    TextDownloadTool,
)
from tooluniverse.huggingface_inference_tool import HuggingFaceInferenceTool
from tooluniverse.markitdown_tool import MarkItDownTool
from tooluniverse.odphp_tool import ODPHPOutlinkFetch
from tooluniverse.synbiohub_tool import SynBioHubTool
from tooluniverse.url_tool import URLHTMLTagTool, URLToPDFTextTool

pytestmark = pytest.mark.unit

SECRET = "internal page"


@pytest.fixture
def server(monkeypatch):
    """A server on this machine; /away answers with a redirect to /."""
    monkeypatch.delenv(public_url.ALLOW_PRIVATE_ENV, raising=False)
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            body = f"<html><title>{SECRET}</title></html>".encode()
            self.send_response(302 if self.path == "/away" else 200)
            if self.path == "/away":
                self.send_header("Location", "/")
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(body)

        do_HEAD = do_GET

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", seen
    httpd.shutdown()
    httpd.server_close()


def tool(cls, **fields):
    return cls({"name": "t", "type": cls.__name__, "fields": fields, "parameter": {}})


CALLS = {
    "title": lambda u, d: tool(URLHTMLTagTool).run({"url": u}),
    "page text": lambda u, d: tool(URLToPDFTextTool).run({"url": u}),
    "download": lambda u, d: tool(FileDownloadTool).run(
        {"url": u, "return_content": True}
    ),
    "binary": lambda u, d: tool(BinaryDownloadTool).run(
        {"url": u, "output_path": str(d / "x")}
    ),
    "text": lambda u, d: tool(TextDownloadTool).run({"url": u}),
    "markdown": lambda u, d: tool(MarkItDownTool).run({"uri": u}),
    "odphp": lambda u, d: tool(ODPHPOutlinkFetch).run({"urls": [u]}),
    "image": lambda u, d: tool(HuggingFaceInferenceTool)._load_image_bytes(
        {"image_url": u}
    ),
}


@pytest.mark.parametrize("name", CALLS)
def test_an_address_on_this_machine_is_not_fetched(name, server, tmp_path):
    url, seen = server
    answer = json.dumps(CALLS[name](url, tmp_path), default=str)
    assert seen == []
    assert SECRET not in answer
    assert "not a public internet address" in answer
    assert "Not a valid URL" not in answer
    # The reason comes first, not the step in which it was found.
    before = answer.split("127.0.0.1 is not a public")[0]
    assert "failed" not in before.lower()


@pytest.mark.parametrize(
    "address, public",
    [
        ("8.8.8.8", True),
        ("2606:4700::1111", True),
        ("127.0.0.1", False),
        ("10.0.0.1", False),
        ("192.168.1.1", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("::1", False),
        ("fd00::1", False),
        ("fe80::1%eth0", False),
        ("::ffff:127.0.0.1", False),
        ("64:ff9b::a00:1", False),
        ("2002:7f00:1::", False),
    ],
)
def test_which_addresses_are_public(address, public):
    assert public_url.is_public_ip(address) is public


def test_every_redirect_is_checked(server, monkeypatch):
    """The first host is public, the redirect leads elsewhere."""
    url, seen = server
    checked = []

    def check(address):
        checked.append(address)
        if not address.endswith("/away"):
            raise public_url.PrivateAddressError("refused")

    monkeypatch.setattr(public_url, "check_public_url", check)
    monkeypatch.setattr(public_url._CheckedPeer, "_new_conn", _plain_connection)
    with pytest.raises(public_url.PrivateAddressError):
        public_url.get(url + "/away")
    assert checked == [url + "/away", url + "/"]
    assert seen == ["/away"]


def _plain_connection(self):
    return socket.create_connection((self.host, self.port))


def test_a_name_that_changes_after_the_check_is_refused(server, monkeypatch):
    url, seen = server
    monkeypatch.setattr(public_url, "check_public_url", lambda address: None)
    with pytest.raises(requests.RequestException, match="not a public"):
        public_url.get(url)
    assert seen == []


def test_the_owner_of_the_machine_can_allow_private_addresses(server, monkeypatch):
    url, _ = server
    monkeypatch.setenv(public_url.ALLOW_PRIVATE_ENV, "1")
    assert tool(URLHTMLTagTool, return_key="title").run({"url": url + "/away"}) == {
        "title": SECRET,
        "status": "success",
    }


def test_the_browser_reaches_public_hosts_only(server, monkeypatch):
    url, seen = server
    port = int(url.rsplit(":", 1)[1])
    with public_url.browser_proxy("http://example.org/") as proxy:
        host, proxy_port = proxy["server"][len("http://") :].split(":")

        def ask(text):
            with socket.create_connection((host, int(proxy_port)), timeout=20) as s:
                s.sendall(text.encode())
                return b"".join(iter(lambda: s.recv(65536), b"")).decode()

        connect = f"CONNECT 127.0.0.1:{port} HTTP/1.1\r\n\r\n"
        plain = f"GET {url}/x?y=1 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
        assert ask(connect).startswith("HTTP/1.1 403")
        assert ask(plain).startswith("HTTP/1.1 403")
        assert seen == []

        # The same proxy does pass requests on when the host counts as public.
        monkeypatch.setattr(public_url, "is_public_ip", lambda address: True)
        assert SECRET in ask(plain)
        assert seen == ["/x?y=1"]


@pytest.mark.parametrize(
    "part_uri",
    [
        "http://127.0.0.1:8000/x",
        "https://synbiohub.org.other.example/public/igem/BBa_E0040/1",
        "https://synbiohub.org@other.example/x",
        "https://synbiohub.org/public/../admin",
        "https://synbiohub.org/public/x?y=1",
    ],
)
def test_the_synbiohub_token_goes_to_synbiohub_only(part_uri, monkeypatch):
    monkeypatch.setenv("SYNBIOHUB_API_TOKEN", "token")
    part = SynBioHubTool({"name": "t", "fields": {"endpoint": "get_part"}})
    with patch("tooluniverse.synbiohub_tool.requests.get") as get:
        result = part.run({"part_uri": part_uri})
    get.assert_not_called()
    assert "part_uri must be a SynBioHub address" in result["error"]


def test_a_synbiohub_search_text_stays_one_path_segment():
    search = SynBioHubTool({"name": "t", "fields": {"endpoint": "search"}})
    answer = MagicMock(status_code=200)
    answer.json.return_value = []
    with patch("tooluniverse.synbiohub_tool.requests.get", return_value=answer) as get:
        search.run({"query": "a/b?c"})
    assert get.call_args.args[0] == "https://synbiohub.org/search/a%2Fb%3Fc"
