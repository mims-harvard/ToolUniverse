"""download_text_content named the server's codec, not the one it decoded with.

The tool's own return_schema says ``encoding`` is "the character encoding used
to decode it", and warns that a wrong value there corrupts non-ASCII text
silently -- but when the caller supplied ``encoding``, the answer still
reported ``response.encoding``, the server's declaration. So a body decoded as
latin-1 came back labelled utf-8.
"""

import json
import unittest
from importlib.resources import files
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

from tooluniverse.file_download_tool import TextDownloadTool  # noqa: E402

_CONFIG = {
    c["name"]: c
    for c in json.loads(
        (files("tooluniverse.data") / "file_download_tools.json").read_text(
            encoding="utf-8"
        )
    )
}["download_text_content"]

# 'é' as UTF-8; latin-1 decodes the same two bytes as 'Ã©'.
_BODY = "caf\u00e9".encode("utf-8")


def _response(body=_BODY, declared="utf-8"):
    resp = MagicMock()
    resp.status_code = 200
    resp.content = body
    resp.encoding = declared
    resp.text = body.decode(declared)
    resp.headers = {"Content-Type": f"text/plain;charset={declared}"}
    resp.raise_for_status.return_value = None
    return resp


class EncodingFieldNamesTheCodecActuallyUsedTest(unittest.TestCase):
    def test_a_caller_supplied_codec_is_what_gets_reported(self):
        tool = TextDownloadTool(_CONFIG)
        with patch(
            "tooluniverse.file_download_tool.public_url.get", return_value=_response()
        ):
            out = tool.run({"url": "https://example.org/x.txt", "encoding": "latin-1"})
        self.assertEqual(out["content"], "caf\u00c3\u00a9")
        self.assertEqual(out["encoding"], "latin-1")
        self.assertEqual(out["declared_encoding"], "utf-8")
        self.assertEqual(out["encoding_source"], "caller")

    def test_without_an_argument_the_servers_codec_is_reported(self):
        tool = TextDownloadTool(_CONFIG)
        with patch(
            "tooluniverse.file_download_tool.public_url.get", return_value=_response()
        ):
            out = tool.run({"url": "https://example.org/x.txt"})
        self.assertEqual(out["content"], "caf\u00e9")
        self.assertEqual(out["encoding"], "utf-8")
        self.assertEqual(out["encoding_source"], "server/auto-detected")


class ADecodeFailureSaysItWasTheCodecTest(unittest.TestCase):
    def test_undecodable_body_blames_the_encoding_not_the_download(self):
        tool = TextDownloadTool(_CONFIG)
        with patch(
            "tooluniverse.file_download_tool.public_url.get", return_value=_response()
        ):
            out = tool.run({"url": "https://example.org/x.txt", "encoding": "ascii"})
        self.assertEqual(out["status"], "error")
        self.assertIn("ascii", out["error"])
        self.assertIn("downloaded", out["error"])

    def test_an_unknown_codec_name_is_named(self):
        tool = TextDownloadTool(_CONFIG)
        with patch(
            "tooluniverse.file_download_tool.public_url.get", return_value=_response()
        ):
            out = tool.run({"url": "https://example.org/x.txt", "encoding": "utf-99"})
        self.assertEqual(out["status"], "error")
        self.assertIn("utf-99", out["error"])


if __name__ == "__main__":
    unittest.main()
