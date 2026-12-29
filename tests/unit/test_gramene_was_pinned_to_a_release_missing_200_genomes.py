"""Gramene was pinned to release 62, which carries a quarter of its genomes.

Enumerated live 2026-12-29, release by release, from the tool's own base URL:

    v62  67 genomes,  2,508,671 genes; /genes?q= and /taxonomy?q= answer
    v65  HTTP 503
    v66-v68  /genes?q= answers nothing
    v69, v70  collection `q` answers nothing; /search (Solr) answers
    v70  267 genomes, 16,127,051 genes -- and the API root redirects to it
    v71, v72  do not exist (an HTML 404 page)

So the pin was not merely stale: Gramene_search_species("Arachis") returned
``{"status": "success", ..., "data": []}`` on v62 for peanut, a crop whose
genome Gramene carries (taxon 3818, 83,107 genes), and the same for pineapple,
oat and asparagus -- 200 genomes of the 267 were unreachable.

On the current release the gene search had to move to the Solr core at
/search, which also reports an exact numFound, so the old look-ahead row (and
the claim that "Gramene caps a page at 200 rows", which rows=500 disproves) are
gone.
"""

import json
from pathlib import Path

import pytest

import tooluniverse
from tooluniverse.gramene_tool import GRAMENE_BASE, GrameneTool

DATA_DIR = Path(tooluniverse.__file__).parent / "data"


def _tool(operation):
    return GrameneTool(
        {
            "name": f"Gramene_{operation}",
            "type": "GrameneTool",
            "fields": {"operation": operation},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def test_the_release_is_the_one_the_api_root_redirects_to():
    assert GRAMENE_BASE == "https://data.gramene.org/v70"


def test_a_page_of_500_rows_is_not_clamped_to_200():
    """The 200-row cap was the wrapper's own, attributed to Gramene."""
    assert _tool("search_genes")._rows({"rows": 500}) == 500


def test_gene_search_asks_the_core_that_answers_and_reports_its_total(monkeypatch):
    calls = []

    def fake_get(collection, params):
        calls.append((collection, params))
        if collection == "search":
            return {
                "response": {
                    "numFound": 13,
                    "docs": [{"id": "Os06g0133000", "name": "WX1"}],
                }
            }
        return [
            {
                "_id": "Os06g0133000",
                "name": "WX1",
                "location": {"region": "6", "start": 1765622},
                "xrefs": [{"db": "RAP-DB", "ids": ["WX1"]}],
            }
        ]

    tool = _tool("search_genes")
    monkeypatch.setattr(tool, "_get", fake_get)
    result = tool.run({"query": "waxy", "taxon_id": 39947, "rows": 1})

    assert [c[0] for c in calls] == ["search", "genes"]
    # Release 70 gives each assembly its own taxon id (NCBI id * 1000 + an
    # index), so a plain NCBI id has to be widened to that species' block.
    assert calls[0][1]["fq"] == "taxon_id:[39947000 TO 39947999]"
    assert calls[1][1] == {"idList": "Os06g0133000"}
    assert result["status"] == "success"
    # The exact total, not a look-ahead guess.
    assert result["total"] == 13
    assert result["has_more"] is True
    assert result["next_start"] == 1
    assert result["release"] == "v70"
    # The caller is promised genomic location and cross-references, which the
    # search core does not carry.
    assert "location" in result["data"][0]
    assert "xrefs" in result["data"][0]


def test_a_taxon_id_already_in_the_releases_form_is_used_as_given(monkeypatch):
    calls = []
    tool = _tool("search_genes")

    def fake_get(collection, params):
        calls.append((collection, params))
        if collection == "search":
            return {"response": {"numFound": 0, "docs": []}}
        return []

    monkeypatch.setattr(tool, "_get", fake_get)
    tool.run({"query": "waxy", "taxon_id": 39947001})
    assert calls[0][1]["fq"] == "taxon_id:39947001"


def test_a_taxon_id_that_is_not_a_number_is_refused(monkeypatch):
    tool = _tool("search_genes")
    monkeypatch.setattr(
        tool, "_get", lambda *a, **k: pytest.fail("should not reach Gramene")
    )
    result = tool.run({"query": "waxy", "taxon_id": "not a number"})
    assert result["status"] == "error"


def test_species_search_matches_names_and_synonyms_in_the_release(monkeypatch):
    taxa = [
        {"_id": 3817, "name": "Arachis", "synonym": []},
        {"_id": 3818, "name": "Arachis hypogaea", "synonym": ["peanut", "goober"]},
        {"_id": 4577, "name": "Zea mays", "synonym": ["maize"]},
    ]
    tool = _tool("search_species")
    monkeypatch.setattr(tool, "_get", lambda collection, params: taxa)

    peanut = tool.run({"query": "peanut"})
    assert [r["_id"] for r in peanut["data"]] == [3818]
    assert peanut["total"] == 1

    arachis = tool.run({"query": "Arachis"})
    assert [r["_id"] for r in arachis["data"]] == [3817, 3818]

    maize = tool.run({"query": "maize"})
    assert [r["_id"] for r in maize["data"]] == [4577]

    everything = tool.run({})
    assert everything["total"] == 3


def test_species_paging_reports_the_whole_match_count(monkeypatch):
    taxa = [{"_id": i, "name": f"Oryza sp{i}", "synonym": []} for i in range(43)]
    tool = _tool("search_species")
    monkeypatch.setattr(tool, "_get", lambda collection, params: taxa)
    page = tool.run({"query": "Oryza", "rows": 3})
    assert page["returned"] == 3
    assert page["total"] == 43
    assert page["next_start"] == 3
    last = tool.run({"query": "Oryza", "rows": 3, "start": 40})
    assert last["has_more"] is False
    assert last["next_start"] is None


def test_json_labelled_text_plain_is_still_parsed(monkeypatch):
    """Solr answers /search with JSON under a text/plain content-type."""

    class _Response:
        status_code = 200
        headers = {"content-type": "text/plain;charset=utf-8"}
        url = f"{GRAMENE_BASE}/search"
        text = '{"response": {"numFound": 0, "docs": []}}'

        def json(self):
            return {"response": {"numFound": 0, "docs": []}}

    tool = _tool("search_genes")
    monkeypatch.setattr(tool.session, "get", lambda *a, **k: _Response())
    assert tool._get("search", {"q": "waxy"}) == {
        "response": {"numFound": 0, "docs": []}
    }


def test_the_config_promises_what_the_release_serves():
    configs = json.loads((DATA_DIR / "gramene_tools.json").read_text())
    for config in configs:
        page = config["return_schema"]["oneOf"][0]["properties"]
        assert "total" in page, config["name"]
        assert "release" in page, config["name"]
