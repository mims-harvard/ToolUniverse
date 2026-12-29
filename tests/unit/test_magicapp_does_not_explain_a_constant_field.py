"""MAGICapp explained isLatestPublished in a way that is false for every row.

`GET https://api.magicapp.org/api/v1/guidelines?limit=500&offset=0` returns the
whole public catalogue in one page. On 2026-12-28 that was 467 rows with
isLatestPublished False in all 467 and True in none, so the field separates
nothing a caller can see.

The tool's metadata told an agent "isLatestPublished false means publishedId is
a superseded version", and the config told it to "check isLatestPublished before
using it" -- advice that would make an agent discard every published guideline
in the catalogue. The field is kept (the API answers it, and this tree's
silent-failures rule is to carry what the API answered) and the claim about it
is replaced by what was measured.

Offline: the catalogue is a fixed list and the HTTP layer is patched.
"""

import json
from pathlib import Path

import pytest

from tooluniverse import magicapp_tool as M

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"


class _Response:
    def __init__(self, body):
        self.body, self.status_code = body, 200

    def raise_for_status(self):
        return None

    def json(self):
        return self.body


CATALOGUE = [
    {
        "guidelineId": 1000 + i,
        "publishedId": i,
        "name": f"Guideline {i}",
        "owner": "WHO",
        "institutionName": "WHO",
        "description": "",
        "language": "en",
        # As the live API answers it: false on every public row.
        "isLatestPublished": False,
        "shortCode": f"c{i}",
    }
    for i in range(1, 4)
]


@pytest.fixture
def tool(monkeypatch):
    monkeypatch.setattr(M, "_cache", {"rows": None, "fetched": 0.0})

    def fake(session, method, url, params=None, timeout=None, max_attempts=None):
        start = params["offset"]
        return _Response(CATALOGUE[start : start + params["limit"]])

    monkeypatch.setattr(M, "request_with_retry", fake)
    config = next(
        t
        for t in json.loads((DATA / "clinical_guidelines_tools.json").read_text())
        if t["name"] == "MAGICapp_list_guidelines"
    )
    return M.MAGICappGuidelineListTool(config)


def test_no_metadata_text_calls_a_row_superseded(tool):
    """The claim an agent reads out of the answer itself."""
    metadata = tool.run({})["metadata"]
    blob = json.dumps(metadata)
    assert "superseded version" not in blob
    assert "isLatestPublished false means" not in blob


def test_the_metadata_says_the_field_separates_nothing(tool):
    out = tool.run({})
    assert "isLatestPublished" in out["metadata"]
    note = out["metadata"]["isLatestPublished"]
    assert "467" in note
    assert "does not mean" in note
    # And the field is still passed through, as the API answered it.
    assert out["data"][0]["isLatestPublished"] is False


def test_the_config_does_not_tell_an_agent_to_gate_on_the_field():
    config = next(
        t
        for t in json.loads((DATA / "clinical_guidelines_tools.json").read_text())
        if t["name"] == "MAGICapp_list_guidelines"
    )
    blob = json.dumps(config)
    assert "check isLatestPublished before using it" not in blob
    assert "False when publishedId is a superseded published version" not in blob


def test_the_module_no_longer_quotes_a_stale_catalogue_size():
    source = Path(M.__file__).read_text()
    assert "15 of 464" not in source
    assert "467" in source
