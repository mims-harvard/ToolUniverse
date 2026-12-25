"""RNAcentral and PubTator: a web page served with HTTP 200 is not the answer."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tooluniverse.pubtator_tool import PubTatorTool
from tooluniverse.rnacentral_genome_tool import RNAcentralGenomeTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src/tooluniverse/data"
PAGE = "<html><body>Down for maintenance</body></html>"


class _Page:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return PAGE.encode()


def test_rnacentral_page_is_not_a_sequence():
    """The words of the page came back as the RNA sequence."""
    tool = RNAcentralGenomeTool({"name": "x", "fields": {"operation": "sequence"}})
    with patch("tooluniverse.rnacentral_genome_tool.urlopen", return_value=_Page()):
        answer = tool.run({"urs_id": "URS00003B7674", "operation": "sequence"})
    assert answer["status"] == "error"
    assert "Down for" not in json.dumps(answer)


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("PubTator3_EntityAutocomplete", {"text": "BRAF"}),
        ("PubTator3_LiteratureSearch", {"query": "BRAF"}),
    ],
)
def test_pubtator_page_is_an_error(name, arguments):
    configs = json.loads((DATA / "pubtator_tools.json").read_text("utf-8"))
    tool = PubTatorTool(next(c for c in configs if c["name"] == name))
    page = SimpleNamespace(
        ok=True,
        status_code=200,
        headers={"Content-Type": "text/html; charset=utf-8"},
        text=PAGE,
        content=PAGE.encode(),
        raise_for_status=lambda: None,
    )
    with patch("tooluniverse.pubtator_tool.requests.request", return_value=page):
        answer = tool.run(arguments)
    assert answer["status"] == "error" and answer["retryable"] is True
