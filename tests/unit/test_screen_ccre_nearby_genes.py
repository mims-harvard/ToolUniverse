"""SCREEN_search_cCREs_by_region reads the registry it says it reads.

Two faults, both measured live 2026-12-28 against the old GraphQL host
(ga.staging.wenglab.org) and the Registry of cCREs V4 served by the UCSC
Genome Browser API:

1. The host serves the registry from before V4. chr1:10000-30000 came back as
   a success with zero elements, where V4 holds five (EH38E2776516,
   EH38E2776517, EH38E3951272, EH38E3951273, EH38E3951274). The beta-globin
   locus chr11:5225000-5230000 gave 4 elements where V4 has 10.
2. Its promoter and enhancer signals are the other way round. For
   EH38E1516908 it reported promoter_zscore 1.91 and enhancer_zscore 5.78,
   while the registry's H3K4me3 max-Z for that element is 5.83 and its
   H3K27ac max-Z is 1.92 -- so a promoter-marked element arrived with its
   promoter mark reported as its enhancer mark.

The element_type argument was also passed to the API as a hint and did
nothing: element_type='PLS' over the beta-globin locus returned the same
pELS and dELS rows. It is now a filter, and each element carries the three
nearest RefSeq genes.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from jsonschema import validate

from tooluniverse.screen_ccre_tool import ScreenCcreTool

pytestmark = pytest.mark.unit

_CONFIG_PATH = (
    Path(__file__).resolve().parents[2]
    / "src/tooluniverse/data/screen_ccre_tools.json"
)


def _region_config():
    for tool in json.loads(_CONFIG_PATH.read_text()):
        if tool["name"] == "SCREEN_search_cCREs_by_region":
            return tool
    raise AssertionError("SCREEN_search_cCREs_by_region not in config")


# Verbatim rows of the V4 registry at the beta-globin locus, as the UCSC
# Genome Browser API returns them.
_CCRES = [
    {
        "chrom": "chr11",
        "chromStart": 5225508,
        "chromEnd": 5225850,
        "name": "EH38E1516908",
        "cCRE_class": "Proximal enhancer",
        "DNase_maxZ": 5.48,
        "H3K4me3_maxZ": 5.83,
        "H3K27ac_maxZ": 1.92,
        "CTCF_maxZ": 2.65,
    },
    {
        "chrom": "chr11",
        "chromStart": 5226927,
        "chromEnd": 5227275,
        "name": "EH38E1516910",
        "cCRE_class": "Promoter",
        "DNase_maxZ": 6.97,
        "H3K4me3_maxZ": 2.88,
        "H3K27ac_maxZ": 1.44,
        "CTCF_maxZ": 1.3,
    },
]
_GENES = [
    {"name": "NM_000518.5", "name2": "HBB", "txStart": 5225463, "txEnd": 5229395},
    {"name": "NM_000519.4", "name2": "HBD", "txStart": 5253908, "txEnd": 5264887},
]


def _run(arguments, ccres=None, genes=None, gene_error=None):
    def track(_self, _genome, track_name, *_args):
        if track_name == "cCREregistry":
            return (_CCRES if ccres is None else ccres), None
        if gene_error:
            return None, gene_error
        return (_GENES if genes is None else genes), None

    with patch.object(ScreenCcreTool, "_ucsc_track", track):
        return ScreenCcreTool(_region_config()).run(arguments)


def _rows(**kwargs):
    return _run(
        {"chrom": "chr11", "start": 5225000, "end": 5230000, "assembly": "GRCh38"},
        **kwargs,
    )["data"]


def test_the_promoter_mark_is_reported_as_the_promoter_mark():
    by_acc = {r["accession"]: r for r in _rows()}
    element = by_acc["EH38E1516908"]
    assert element["promoter_zscore"] == 5.83, "H3K4me3 and H3K27ac are swapped"
    assert element["enhancer_zscore"] == 1.92
    assert element["k4me3_max"] == 5.83
    assert element["dnase_zscore"] == 5.48


def test_the_v4_class_is_reported_both_ways():
    by_acc = {r["accession"]: r for r in _rows()}
    assert by_acc["EH38E1516910"]["element_type"] == "PLS"
    assert by_acc["EH38E1516910"]["element_class"] == "Promoter"
    assert by_acc["EH38E1516910"]["is_proximal"] is True
    assert by_acc["EH38E1516908"]["element_type"] == "pELS"


def test_element_type_actually_filters():
    rows = _run(
        {
            "chrom": "chr11",
            "start": 5225000,
            "end": 5230000,
            "element_type": "PLS",
        }
    )["data"]
    assert [r["accession"] for r in rows] == ["EH38E1516910"]


def test_a_class_name_the_registry_does_not_have_is_refused():
    result = _run(
        {"chrom": "chr11", "start": 5225000, "end": 5230000, "element_type": "enhancer?"}
    )
    assert result["status"] == "error"
    assert "Unknown element_type" in result["error"]


def test_nearby_genes_carry_the_nearest_genes():
    by_acc = {r["accession"]: r for r in _rows()}
    assert by_acc["EH38E1516908"]["nearby_genes"] == ["HBB", "HBD"]


def test_unreadable_gene_track_gives_null_not_an_empty_list():
    """An empty list would claim the element lies near no gene."""
    rows = _rows(gene_error="UCSC Genome Browser API returned HTTP 503")
    assert all(r["nearby_genes"] is None for r in rows)


def test_a_failing_registry_request_is_an_error_not_an_empty_locus():
    def track(_self, *_args):
        return None, "UCSC Genome Browser API returned HTTP 500"

    with patch.object(ScreenCcreTool, "_ucsc_track", track):
        result = ScreenCcreTool(_region_config()).run(
            {"chrom": "chr11", "start": 5225000, "end": 5230000}
        )
    assert result["status"] == "error"
    assert "500" in result["error"]


def test_a_region_too_large_to_read_is_refused():
    result = _run({"chrom": "chr1", "start": 1, "end": 100_000_000})
    assert result["status"] == "error"
    assert "at most" in result["error"]


def test_the_answer_names_the_registry_version():
    metadata = _run({"chrom": "chr11", "start": 5225000, "end": 5230000})["metadata"]
    assert "V4" in metadata["registry_version"]


def test_output_matches_return_schema():
    validate(instance=_rows(), schema=_region_config()["return_schema"])
