"""The HCA file manifest must say that its file list is one page.

``hca_get_file_manifest`` reported ``total_files`` beside a slice of the files
and nothing about the cut: measured live on 2026-12-29, project
53c53cd4-8127-4e12-bc7f-8fe1610a715c with ``limit: 2`` answered
``"total_files": 75`` and two file rows, while its sibling
``hca_search_projects`` already reports ``has_more`` and Azul's ``next``
cursor for exactly the same situation.
"""

from typing import Any

import pytest

from tooluniverse.hca_tool import HCATool

pytestmark = pytest.mark.unit

_NEXT = "https://service.azul.data.humancellatlas.org/index/files?search_after=x"


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self._payload


def _page(file_count: int, total: int, next_url):
    return {
        "hits": [
            {"files": [{"name": f"f{i}.loom", "format": "loom"}]}
            for i in range(file_count)
        ],
        "pagination": {"count": file_count, "total": total, "next": next_url},
    }


def _tool() -> HCATool:
    return HCATool({"name": "hca_get_file_manifest"})


def _patch(monkeypatch, payload) -> None:
    monkeypatch.setattr(
        "tooluniverse.hca_tool.requests.get",
        lambda url, **kwargs: _Response(payload),
    )


def test_a_cut_manifest_says_so(monkeypatch) -> None:
    _patch(monkeypatch, _page(2, 75, _NEXT))

    result: dict[str, Any] = _tool().run(
        {"action": "get_file_manifest", "project_id": "p", "limit": 2}
    )

    assert result["total_files"] == 75
    assert len(result["files"]) == 2
    assert result["returned"] == 2, (
        "the manifest reported a total of 75 beside two files and nothing "
        f"about the cut: {sorted(result)}"
    )
    assert result["has_more"] is True
    assert result["next"] == _NEXT
    assert result["result_set_complete"] is False


def test_a_whole_manifest_says_so(monkeypatch) -> None:
    _patch(monkeypatch, _page(3, 3, None))

    result = _tool().run(
        {"action": "get_file_manifest", "project_id": "p", "limit": 10}
    )

    assert result["returned"] == 3
    assert result["has_more"] is False
    assert result["next"] is None
    assert result["result_set_complete"] is True
