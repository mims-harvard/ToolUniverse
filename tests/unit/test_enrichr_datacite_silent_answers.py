"""Enrichr and DataCite: unknown names, ignored filters and very large answers."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tooluniverse.datacite_tool import DataCiteRESTTool
from tooluniverse.enrichr_ext_tool import EnrichrExtTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src/tooluniverse/data"
HIT = [1, "p53 signaling pathway", 8e-10, 1155.1, 24175.5, ["TP53"], 4e-8, 0, 0]


def _tool(cls, file, name):
    configs = json.loads((DATA / file).read_text("utf-8"))
    return cls(next(c for c in configs if c["name"] == name))


def _answer(payload):
    return SimpleNamespace(
        status_code=200, json=lambda: payload, raise_for_status=lambda: None, text=""
    )


def _enrichr(name, gene_map=None):
    """Enrichr answers {} for an unknown library and [] when nothing overlaps."""
    known = {"KEGG_2021_Human": [HIT], "GO_Empty": []}

    def get(url, params=None, timeout=None):
        if url.endswith("/genemap"):
            return _answer({"gene": gene_map})
        library = params["backgroundType"]
        return _answer({library: known[library]} if library in known else {})

    tool = _tool(EnrichrExtTool, "enrichr_ext_tools.json", name)
    tool.session = SimpleNamespace(
        get=get, post=lambda *a, **k: _answer({"userListId": 1})
    )
    return tool


def test_an_unknown_library_is_an_error_not_zero_terms():
    tool = _enrichr("Enrichr_enrich")
    answer = tool.run(
        {"operation": "enrich", "gene_list": ["TP53"], "library": "KEGG_2099"}
    )
    assert answer["status"] == "error"
    assert "KEGG_2099" in answer["error"]
    empty = tool.run(
        {"operation": "enrich", "gene_list": ["TP53"], "library": "GO_Empty"}
    )
    assert empty["data"]["total_terms"] == 0


def test_one_unknown_library_among_several_is_named():
    answer = _enrichr("Enrichr_enrich").run(
        {
            "operation": "get_top_enriched",
            "gene_list": ["TP53"],
            "libraries": ["KEGG_2021_Human", "KEGG_2099"],
        }
    )
    results = answer["data"]["results_by_library"]
    assert results["KEGG_2021_Human"]["total_terms"] == 1
    assert "no library 'KEGG_2099'" in results["KEGG_2099"]["error"]


def test_gene_sets_are_cut_per_library_and_the_cut_is_disclosed():
    gene_map = {"Big": [f"set {i}" for i in range(4732)], "Small": ["a", "b"]}
    tool = _enrichr("Enrichr_gene_to_genesets", gene_map)
    data = tool.run({"operation": "gene_to_genesets", "gene": "STAT3"})["data"]
    assert len(data["libraries"]["Big"]) == 20
    assert data["libraries"]["Small"] == ["a", "b"]
    assert data["truncated_libraries"] == {"Big": 4732}
    assert data["total_gene_sets"] == 4734
    whole = tool.run(
        {
            "operation": "gene_to_genesets",
            "gene": "STAT3",
            "max_terms_per_library": 0,
        }
    )["data"]
    assert len(whole["libraries"]["Big"]) == 4732
    assert whole["truncated"] is False


def test_a_symbol_enrichr_does_not_know_is_an_error():
    answer = _enrichr("Enrichr_gene_to_genesets", {}).run(
        {"operation": "gene_to_genesets", "gene": "NOTAGENE"}
    )
    assert answer["status"] == "error"


def _datacite(monkeypatch, arguments, records=()):
    tool = _tool(DataCiteRESTTool, "datacite_tools.json", "DataCite_search_datasets")
    sent = {}

    def request(session, method, url, params=None, **kwargs):
        sent.update(params or {})
        return SimpleNamespace(
            status_code=200,
            ok=True,
            url=url,
            headers={"Content-Type": "application/json"},
            text="",
            raise_for_status=lambda: None,
            json=lambda: {
                "data": list(records),
                "meta": {"total": len(records), "totalPages": 1, "page": 1},
            },
        )

    monkeypatch.setattr("tooluniverse.base_rest_tool.request_with_retry", request)
    return tool.run(arguments), sent


def test_the_publisher_filter_is_sent_in_a_form_datacite_applies(monkeypatch):
    answer, sent = _datacite(
        monkeypatch, {"query": "bird OR owl", "publisher": "Dryad"}
    )
    assert answer["status"] == "success"
    assert sent["query"] == '(bird OR owl) AND publisher.name:"Dryad"'
    assert "publisher" not in sent


def test_a_document_sized_description_is_cut_in_a_search(monkeypatch):
    record = {
        "id": "10.5281/zenodo.25502190",
        "attributes": {
            "descriptions": [{"description": "x" * 895_000}, {"description": "y"}]
        },
    }
    answer, _ = _datacite(monkeypatch, {"query": "brain"}, [record])
    assert len(json.dumps(answer)) < 10_000
    first = answer["data"][0]["attributes"]["descriptions"][0]
    assert first["description_total_chars"] == 895_000
    assert answer["metadata"]["shortened_descriptions"] == [record["id"]]
