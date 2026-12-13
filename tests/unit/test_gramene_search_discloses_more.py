"""Guard: Gramene searches must disclose whether more results exist.

The Gramene collection endpoints (genes, taxonomy, pathways) return a bare list
of matched docs with no total count. The wrapper returned {status, count, data}
where count was just len(the page), so a caller who asked for `rows` records and
got exactly `rows` could not tell a complete result set from a silent
truncation. A look-ahead row (request rows+1, trim it off) sets has_more /
next_start without any numFound from upstream.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.gramene_tool import GrameneTool

pytestmark = pytest.mark.unit


def _tool(op):
    return GrameneTool({"name": f"Gramene_{op}", "fields": {"operation": op}})


def test_more_results_are_disclosed(monkeypatch):
    tool = _tool("search_genes")
    captured = {}

    def fake_get(collection, params):
        captured["params"] = params
        # Upstream has more than the page: return rows+1 docs.
        return [{"_id": f"g{i}"} for i in range(params["rows"])]

    monkeypatch.setattr(tool, "_get", fake_get)
    r = tool._search_genes({"query": "kinase", "rows": 3, "start": 0})

    # The wrapper must look one row past the page it hands back.
    assert captured["params"]["rows"] == 4
    assert r["count"] == 3 and len(r["data"]) == 3
    assert r["has_more"] is True
    assert r["truncated"] is True
    assert r["next_start"] == 3


def test_complete_result_set_says_so(monkeypatch):
    tool = _tool("search_pathways")

    def fake_get(collection, params):
        # Only 2 docs exist though 11 (rows+1) were requested.
        return [{"_id": "p0"}, {"_id": "p1"}]

    monkeypatch.setattr(tool, "_get", fake_get)
    r = tool._search_pathways({"query": "glycolysis", "rows": 10})

    assert r["count"] == 2
    assert r["has_more"] is False
    assert r["next_start"] is None


def test_lookahead_never_exceeds_the_200_cap(monkeypatch):
    """At/above the 200-row cap the effective request stays 200 (no 201).

    Gramene enforces a 200-row page; the look-ahead must not send 201, so at
    the cap has_more is derived from a full page rather than a sentinel row.
    """
    tool = _tool("search_genes")
    captured = {}

    def fake_get(collection, params):
        captured["rows"] = params["rows"]
        return [{"_id": f"g{i}"} for i in range(params["rows"])]  # full page

    monkeypatch.setattr(tool, "_get", fake_get)
    r = tool._search_genes({"query": "kinase", "rows": 99999})

    assert captured["rows"] == 200  # never 201
    assert r["rows"] == 200 and r["count"] == 200
    assert r["has_more"] is True  # full page => possible truncation
    assert r["next_start"] == 200


def test_cap_page_shorter_than_200_is_complete(monkeypatch):
    tool = _tool("search_genes")

    def fake_get(collection, params):
        return [{"_id": f"g{i}"} for i in range(150)]  # fewer than the cap

    monkeypatch.setattr(tool, "_get", fake_get)
    r = tool._search_genes({"query": "kinase", "rows": 200})
    assert r["has_more"] is False
    assert r["next_start"] is None


def test_error_from_upstream_is_passed_through(monkeypatch):
    tool = _tool("search_species")
    monkeypatch.setattr(
        tool, "_get", lambda c, p: {"status": "error", "error": "boom"}
    )
    r = tool._search_species({"query": "Oryza", "rows": 5})
    assert r["status"] == "error" and r["error"] == "boom"
