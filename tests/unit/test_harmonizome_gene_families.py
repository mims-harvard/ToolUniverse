"""Harmonizome gene records carry the HGNC gene family, and it must reach the caller.

A Harmonizome gene record answers `hgncRootFamilies` -- the gene's HGNC family
classification (STAT3 is in "SH2 domain containing") -- alongside the symbol,
name and proteins. Every gene handler (get_gene, search, search_genes) built a
record that dropped it, so the family a gene belongs to never reached the
caller. These guards fail on the pre-fix handlers, which have no gene_families
key, and pass once the field is surfaced.

Measured field (live, 2026-12-13):
  GET /gene/STAT3 -> hgncRootFamilies = [{"name": "SH2 domain containing",
      "href": "/api/1.0/gene_family/SH2+domain+containing"}]
  GET /gene/TP53  -> hgncRootFamilies = []   (empty, so an empty list is right)
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.harmonizome_tool import HarmonizomeTool

pytestmark = pytest.mark.unit


_STAT3 = {
    "symbol": "STAT3",
    "name": "signal transducer and activator of transcription 3",
    "ncbiEntrezGeneId": 6774,
    "synonyms": ["APRF", "ADMIO", "HIES"],
    "description": "a transcription factor",
    "proteins": [{"symbol": "STAT3_HUMAN", "href": "/api/1.0/protein/STAT3_HUMAN"}],
    "hgncRootFamilies": [
        {
            "name": "SH2 domain containing",
            "href": "/api/1.0/gene_family/SH2+domain+containing",
        }
    ],
}


def _response(payload=None, status=200):
    response = MagicMock(status_code=status)
    response.json.return_value = payload
    return response


def test_get_gene_surfaces_hgnc_gene_families():
    tool = HarmonizomeTool({"fields": {"endpoint": "get_gene"}, "timeout": 30})
    with patch(
        "tooluniverse.harmonizome_tool.requests.get",
        return_value=_response(_STAT3),
    ):
        result = tool.run({"gene_symbol": "STAT3"})

    assert result["status"] == "success"
    families = result["data"]["gene_families"]
    assert families == [
        {
            "name": "SH2 domain containing",
            "href": "/api/1.0/gene_family/SH2+domain+containing",
            "url": "https://maayanlab.cloud/Harmonizome/api/1.0/gene_family/SH2+domain+containing",
        }
    ]


def test_get_gene_gene_families_empty_when_no_family():
    """A gene with no HGNC family (TP53) answers an empty list, not a missing key."""
    tp53 = dict(_STAT3, symbol="TP53", hgncRootFamilies=[])
    tool = HarmonizomeTool({"fields": {"endpoint": "get_gene"}, "timeout": 30})
    with patch(
        "tooluniverse.harmonizome_tool.requests.get",
        return_value=_response(tp53),
    ):
        result = tool.run({"gene_symbol": "TP53"})

    assert result["status"] == "success"
    assert result["data"]["gene_families"] == []


def test_search_exact_hit_surfaces_gene_families():
    tool = HarmonizomeTool({"fields": {"endpoint": "search"}, "timeout": 30})
    responses = [
        _response(_STAT3),  # exact /gene/STAT3 lookup
        _response([]),  # /suggest returns nothing more
    ]
    with patch(
        "tooluniverse.harmonizome_tool.requests.get", side_effect=responses
    ):
        result = tool.run({"query": "STAT3", "entity_type": "gene"})

    assert result["status"] == "success"
    row = next(r for r in result["data"] if r["symbol"] == "STAT3")
    assert row["gene_families"] == [
        {
            "name": "SH2 domain containing",
            "href": "/api/1.0/gene_family/SH2+domain+containing",
            "url": "https://maayanlab.cloud/Harmonizome/api/1.0/gene_family/SH2+domain+containing",
        }
    ]
