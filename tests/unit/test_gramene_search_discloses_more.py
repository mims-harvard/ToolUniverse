"""Guard: Gramene searches must disclose whether more results exist.

A page a caller cannot tell from a complete answer is the defect this guards.
It used to be guarded with a look-ahead row, because the MongoDB collection
endpoints return a bare list with no total. On the current release (v70) the
gene search goes to the Solr core at /search, which reports an exact
`numFound`, and the species and pathway searches match over the release's own
lists, whose length is the exact total -- so every answer now carries `total`
and derives has_more from it.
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
        captured.setdefault(collection, params)
        if collection == "search":
            return {
                "response": {
                    "numFound": 818568,
                    "docs": [{"id": f"g{i}"} for i in range(params["rows"])],
                }
            }
        return []

    monkeypatch.setattr(tool, "_get", fake_get)
    r = tool._search_genes({"query": "kinase", "rows": 3, "start": 0})

    # The page asked for is the page requested: no sentinel row needed.
    assert captured["search"]["rows"] == 3
    assert r["count"] == 3 and len(r["data"]) == 3
    assert r["total"] == 818568
    assert r["has_more"] is True
    assert r["truncated"] is True
    assert r["next_start"] == 3


def test_complete_result_set_says_so(monkeypatch):
    tool = _tool("search_pathways")

    def fake_get(collection, params):
        return [
            {"_id": "p0", "name": "Cytosolic glycolysis"},
            {"_id": "p1", "name": "glycolysis II"},
        ]

    monkeypatch.setattr(tool, "_get", fake_get)
    r = tool._search_pathways({"query": "glycolysis", "rows": 10})

    assert r["count"] == 2
    assert r["total"] == 2
    assert r["has_more"] is False
    assert r["next_start"] is None


def test_a_page_at_the_wrapper_cap_still_reports_the_real_total(monkeypatch):
    """500 rows is served; the old 200-row "cap" was never Gramene's."""
    tool = _tool("search_genes")
    captured = {}

    def fake_get(collection, params):
        if collection == "search":
            captured["rows"] = params["rows"]
            return {
                "response": {
                    "numFound": 1200,
                    "docs": [{"id": f"g{i}"} for i in range(params["rows"])],
                }
            }
        return []

    monkeypatch.setattr(tool, "_get", fake_get)
    r = tool._search_genes({"query": "kinase", "rows": 99999})

    assert captured["rows"] == 500
    assert r["rows"] == 500 and r["count"] == 500
    assert r["total"] == 1200
    assert r["has_more"] is True
    assert r["next_start"] == 500


def test_the_last_page_of_a_long_result_set_is_complete(monkeypatch):
    tool = _tool("search_genes")

    def fake_get(collection, params):
        if collection == "search":
            return {
                "response": {
                    "numFound": 150,
                    "docs": [{"id": f"g{i}"} for i in range(50)],
                }
            }
        return []

    monkeypatch.setattr(tool, "_get", fake_get)
    r = tool._search_genes({"query": "kinase", "rows": 50, "start": 100})
    assert r["has_more"] is False
    assert r["next_start"] is None


def test_error_from_upstream_is_passed_through(monkeypatch):
    tool = _tool("search_species")
    monkeypatch.setattr(tool, "_get", lambda c, p: {"status": "error", "error": "boom"})
    r = tool._search_species({"query": "Oryza", "rows": 5})
    assert r["status"] == "error" and r["error"] == "boom"
