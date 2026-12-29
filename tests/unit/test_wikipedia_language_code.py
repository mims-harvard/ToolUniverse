"""The language code decides the host, so only a code is accepted."""

from unittest.mock import patch
from urllib.parse import urlsplit

import pytest
import requests

from tooluniverse.wikipedia_tool import (
    WikipediaContentTool,
    WikipediaSearchTool,
    WikipediaSummaryTool,
)

pytestmark = pytest.mark.unit

TOOLS = [WikipediaSearchTool, WikipediaContentTool, WikipediaSummaryTool]


def hosts_asked(cls, language):
    asked = []

    def send(self, request, **kwargs):
        asked.append(urlsplit(request.url).hostname)
        raise requests.ConnectionError("offline")

    with patch("requests.Session.send", send), patch("time.sleep"):
        answer = cls({"name": "t", "type": cls.__name__}).run(
            {"query": "x", "title": "x", "language": language}
        )
    return set(asked), answer


@pytest.mark.parametrize("cls", TOOLS)
@pytest.mark.parametrize(
    "language", ["example.org/", "example.org?", "example.org#", "a.b", "en\n", 5]
)
def test_anything_but_a_code_is_refused(cls, language):
    asked, answer = hosts_asked(cls, language)
    assert not asked
    assert "language code" in answer["error"]


@pytest.mark.parametrize("cls", TOOLS)
@pytest.mark.parametrize(
    "language, host",
    [
        ("en", "en"),
        ("simple", "simple"),
        ("zh-min-nan", "zh-min-nan"),
        ("be-tarask", "be-tarask"),
        (None, "en"),
    ],
)
def test_language_codes_still_work(cls, language, host):
    assert hosts_asked(cls, language)[0] == {f"{host}.wikipedia.org"}
