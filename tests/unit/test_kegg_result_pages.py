"""KEGG /find and /list answers must come back as a page with a total.

`kegg_find_genes` for "insulin" returned 1.08 MB - every matching gene in every
organism KEGG holds - and `kegg_list_organisms` 1.77 MB, both as one flat list
with no total, no page and no parameter to ask for less (measured in the live
sweep of this shard's shipped examples, 2026-12-24). After the change the same
"insulin" search answers 11 KB with `total_found: 10000` and `has_more: true`.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse.kegg_tool import (
    KEGGFindGenes,
    KEGGListOrganisms,
    KEGGSearchPathway,
)

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "kegg_tools.json"
)


def _config(name):
    for cfg in json.load(open(CONFIG)):
        if cfg["name"] == name:
            return cfg
    raise AssertionError(f"{name} not in kegg_tools.json")


def _text(rows):
    return {"status": "success", "data": "\n".join(rows), "url": "https://rest.kegg.jp"}


def test_find_genes_returns_a_page_and_says_how_many_matched():
    rows = [f"hsa:{i}\tgene {i}, insulin-like" for i in range(2500)]
    tool = KEGGFindGenes(_config("kegg_find_genes"))
    with patch.object(tool, "_make_request", return_value=_text(rows)):
        result = tool.run({"keyword": "insulin"})
    assert result["count"] == 100  # the default page
    assert result["total_found"] == 2500
    assert result["has_more"] is True
    assert "2500" in result["truncation_note"]
    assert "organism" in result["truncation_note"]
    assert len(result["data"]) == 100


def test_find_genes_offset_pages_through_the_rows():
    rows = [f"hsa:{i}\tgene {i}" for i in range(10)]
    tool = KEGGFindGenes(_config("kegg_find_genes"))
    with patch.object(tool, "_make_request", return_value=_text(rows)):
        result = tool.run({"keyword": "insulin", "limit": 3, "offset": 2})
    assert [row["gene_id"] for row in result["data"]] == ["hsa:2", "hsa:3", "hsa:4"]
    assert result["offset"] == 2
    assert result["total_found"] == 10
    assert result["has_more"] is True


def test_a_complete_answer_carries_no_truncation_note():
    rows = ["hsa:1\tone", "hsa:2\ttwo"]
    tool = KEGGFindGenes(_config("kegg_find_genes"))
    with patch.object(tool, "_make_request", return_value=_text(rows)):
        result = tool.run({"keyword": "insulin"})
    assert result["count"] == 2
    assert result["total_found"] == 2
    assert result["has_more"] is False
    assert "truncation_note" not in result


def test_organism_list_is_paged_too():
    rows = [f"T0{i}\torg{i}; Organism {i} (o{i})" for i in range(300)]
    tool = KEGGListOrganisms(_config("kegg_list_organisms"))
    with patch.object(tool, "_make_request", return_value=_text(rows)):
        result = tool.run({"limit": 5})
    assert result["count"] == 5
    assert result["total_found"] == 300
    assert result["data"][0]["organism_code"] == "org0"
    assert result["data"][0]["kegg_genome_id"] == "T00"


def test_pathway_search_is_paged_too():
    rows = [f"path:map{i:05d}\tPathway {i}" for i in range(400)]
    tool = KEGGSearchPathway(_config("kegg_search_pathway"))
    with patch.object(tool, "_make_request", return_value=_text(rows)):
        result = tool.run({"keyword": "metabolism"})
    assert result["count"] == 100
    assert result["total_found"] == 400
    assert result["has_more"] is True


def test_the_page_parameters_are_declared():
    for name in ("kegg_find_genes", "kegg_list_organisms", "kegg_search_pathway"):
        properties = _config(name)["parameter"]["properties"]
        assert "limit" in properties, name
        assert "offset" in properties, name


def test_a_total_at_keggs_own_ceiling_is_a_floor():
    """KEGG answers "insulin" and "kinase" both with exactly 10,000 rows."""
    tool = KEGGFindGenes(_config("kegg_find_genes"))
    rows = [f"hsa:{i}\tgene {i}" for i in range(10000)]
    with patch.object(tool, "_make_request", return_value=_text(rows)):
        result = tool.run({"keyword": "kinase"})
    assert result["total_is_lower_bound"] is True
    assert "at least 10000" in result["truncation_note"]
    with patch.object(tool, "_make_request", return_value=_text(rows[:9999])):
        result = tool.run({"keyword": "kinase"})
    assert result["total_is_lower_bound"] is False


def test_the_last_page_offers_no_next_one():
    tool = KEGGFindGenes(_config("kegg_find_genes"))
    rows = [f"hsa:{i}\tgene {i}" for i in range(10)]
    with patch.object(tool, "_make_request", return_value=_text(rows)):
        result = tool.run({"keyword": "x", "limit": 5, "offset": 5})
    assert result["has_more"] is False
    assert "next page" not in result["truncation_note"]


@pytest.mark.parametrize("keyword", ["zebrafish", "Danio", "DRE"])
def test_an_organism_can_be_looked_up_past_the_first_page(keyword):
    rows = [f"T{i}\tq{i}; Bacterium dreadful {i}" for i in range(300)]
    rows.append("T01004\tdre; Danio rerio (zebrafish)")
    tool = KEGGListOrganisms(_config("kegg_list_organisms"))
    with patch.object(tool, "_make_request", return_value=_text(rows)):
        result = tool.run({"keyword": keyword, "limit": 500})
    codes = [row["organism_code"] for row in result["data"]]
    assert "dre" in codes
    if keyword != "DRE":
        assert codes == ["dre"]
