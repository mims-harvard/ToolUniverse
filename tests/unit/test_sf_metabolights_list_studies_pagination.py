"""Guard: metabolights_list_studies must disclose the catalogue total.

The MetaboLights /ws/studies endpoint answers the full list of study
accessions in a single response (3,805 as of 2026-12). The wrapper paginates
that list client-side (default size 20) but used to report only count=20 and
the page itself, with nothing saying how many studies exist -- so a default
call read as "20 studies exist" instead of "20 of 3,805 shown", an undisclosed
row-axis truncation.

This builds the wrapper's response from a faked upstream payload (no network)
and asserts the page now carries total_count, has_more and next_page. On
origin/main the response has no total_count, so the first assertion goes red.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.metabolights_tool import MetaboLightsRESTTool

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "metabolights_tools.json"
)


def _list_studies_config():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    return [c for c in cfg if c["name"] == "metabolights_list_studies"][0]


class _FakeResponse:
    def __init__(self, payload, url):
        self._payload = payload
        self.status_code = 200
        self.url = url

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_list_studies_reports_the_catalogue_total(monkeypatch):
    tool = MetaboLightsRESTTool(_list_studies_config())
    ids = [f"MTBLS{i}" for i in range(1, 3806)]  # 3,805 studies, as upstream

    def fake_get(url, params=None, timeout=None):
        return _FakeResponse(
            {"content": list(ids), "studies": list(ids)},
            "https://www.ebi.ac.uk/metabolights/ws/studies",
        )

    monkeypatch.setattr(tool.session, "get", fake_get)

    out = tool.run({"size": 20, "page": 0})

    assert out["status"] == "success"
    assert len(out["data"]) == 20
    assert out["count"] == 20
    # The whole point: the page says how big the catalogue is and that more
    # remain, instead of looking like the complete list.
    assert out["total_count"] == 3805
    assert out["has_more"] is True
    assert out["next_page"] == 1


def test_list_studies_last_page_has_no_next(monkeypatch):
    tool = MetaboLightsRESTTool(_list_studies_config())
    ids = [f"MTBLS{i}" for i in range(1, 26)]  # 25 studies

    def fake_get(url, params=None, timeout=None):
        return _FakeResponse(
            {"content": list(ids)},
            "https://www.ebi.ac.uk/metabolights/ws/studies",
        )

    monkeypatch.setattr(tool.session, "get", fake_get)

    out = tool.run({"size": 20, "page": 1})  # second page: ids 21-25

    assert out["total_count"] == 25
    assert out["count"] == 5
    assert out["has_more"] is False
    assert out["next_page"] is None
