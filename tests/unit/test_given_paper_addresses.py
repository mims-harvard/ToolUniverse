"""Paper and guideline readers given an address only reach the public internet."""

import json
import socket
from unittest.mock import patch

import pytest
import requests

from tooluniverse.arxiv_tool import ArXivPDFSnippetsTool
from tooluniverse.core_tool import CorePDFSnippetsTool
from tooluniverse.europe_pmc_tool import (
    EuropePMCFullTextFetchTool,
    EuropePMCFullTextSnippetsTool,
)
from tooluniverse.semantic_scholar_tool import SemanticScholarPDFSnippetsTool
from tooluniverse.unified_guideline_tools import (
    NICEGuidelineFullTextTool,
    WHOGuidelineFullTextTool,
)

pytestmark = pytest.mark.unit

TERMS = {"terms": ["x"]}


@pytest.fixture
def local_server(monkeypatch):
    """A listening socket on this machine; accepting anything is a failure."""
    monkeypatch.delenv("TOOLUNIVERSE_ALLOW_PRIVATE_URLS", raising=False)
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(0.2)
        yield f"http://127.0.0.1:{listener.getsockname()[1]}/x", listener


@pytest.mark.parametrize(
    "cls, arguments",
    [
        (ArXivPDFSnippetsTool, lambda u: {"pdf_url": u, **TERMS}),
        (CorePDFSnippetsTool, lambda u: {"pdf_url": u, **TERMS}),
        (SemanticScholarPDFSnippetsTool, lambda u: {"open_access_pdf_url": u, **TERMS}),
        (EuropePMCFullTextFetchTool, lambda u: {"fulltext_xml_url": u}),
        (EuropePMCFullTextSnippetsTool, lambda u: {"fulltext_xml_url": u, **TERMS}),
        (NICEGuidelineFullTextTool, lambda u: {"url": u + "?nice.org.uk"}),
        (WHOGuidelineFullTextTool, lambda u: {"url": u + "?who.int"}),
    ],
)
def test_an_address_on_this_machine_is_not_opened(cls, arguments, local_server):
    url, listener = local_server
    with (
        patch("time.sleep"),
        patch(f"{cls.__module__}.MARKITDOWN_AVAILABLE", True, create=True),
    ):
        tool = cls({"name": "t", "type": cls.__name__, "fields": {}})
        try:
            answer = tool.run(arguments(url))
        except requests.RequestException as error:  # the engine turns it into a value
            answer = {"error": str(error)}
    assert '"error' in json.dumps(answer, default=str)
    assert "failed" not in str(answer["error"]).lower()
    assert not answer.get("retryable")
    with pytest.raises(socket.timeout):
        listener.accept()


@pytest.mark.parametrize(
    "url, allowed",
    [
        ("https://www.nice.org.uk/guidance/ng28", True),
        ("https://nice.org.uk/guidance/ng28", True),
        ("https://nice.org.uk.other.example/", False),
        ("https://other.example/?nice.org.uk", False),
        ("https://nice.org.uk@other.example/", False),
    ],
)
def test_a_guideline_address_is_on_the_publisher_site(url, allowed):
    from tooluniverse.unified_guideline_tools import _is_on

    assert _is_on(url, "nice.org.uk") is allowed
