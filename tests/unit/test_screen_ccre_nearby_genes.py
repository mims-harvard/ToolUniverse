"""SCREEN_search_cCREs_by_region returned each cCRE's coordinates, class and
chromatin-signal z-scores, but dropped the protein-coding gene(s) SCREEN
associates with the element. SCREEN carries them per element (genesallpc.pc),
and the gene a regulatory element acts near is the central question for a
candidate cis-regulatory element, so a locus scan that omitted them could not
answer "which gene does this enhancer regulate" even though the API had.

Measured live 2026-12-12 at the beta-globin locus (chr11:5220000-5260000,
GRCh38): the HBB promoter/enhancer elements come back with
['HBB','SSU72P3','HBD'] and the gamma-globin elements with
['HBG2', ..., 'HBG1'].
"""

import json
from unittest.mock import patch

import pytest
from jsonschema import validate

from tooluniverse.screen_ccre_tool import ScreenCcreTool

pytestmark = pytest.mark.unit


def _region_config():
    with open("src/tooluniverse/data/screen_ccre_tools.json") as handle:
        for tool in json.load(handle):
            if tool["name"] == "SCREEN_search_cCREs_by_region":
                return tool
    raise AssertionError("SCREEN_search_cCREs_by_region not in config")


# A trimmed copy of a real cCRESCREENSearch reply at the beta-globin locus.
_PAYLOAD = {
    "data": {
        "cCRESCREENSearch": [
            {
                "chrom": "chr11",
                "start": 5226930,
                "len": 300,
                "pct": "PLS",
                "ctcf_zscore": 1.1,
                "dnase_zscore": 6.0,
                "enhancer_zscore": 2.0,
                "promoter_zscore": 5.5,
                "info": {
                    "accession": "EH38E2941857",
                    "isproximal": False,
                    "ctcfmax": 0.5,
                    "k4me3max": 3.0,
                    "k27acmax": 2.0,
                },
                "genesallpc": {
                    "pc": {
                        "intersecting_genes": [
                            {"name": "HBB"},
                            {"name": "SSU72P3"},
                            {"name": "HBD"},
                        ]
                    }
                },
            },
            {
                "chrom": "chr11",
                "start": 5249999,
                "len": 200,
                "pct": "pELS",
                "ctcf_zscore": 0.2,
                "dnase_zscore": 3.5,
                "enhancer_zscore": 3.5,
                "promoter_zscore": 0.1,
                "info": {
                    "accession": "EH38E1516950",
                    "isproximal": False,
                    "ctcfmax": 0.1,
                    "k4me3max": 0.5,
                    "k27acmax": 2.5,
                },
                # SCREEN reports no protein-coding gene for this element.
                "genesallpc": {"pc": {"intersecting_genes": []}},
            },
        ]
    }
}


def _run():
    tool = ScreenCcreTool(_region_config())
    with patch.object(ScreenCcreTool, "_post", return_value=_PAYLOAD):
        return tool.run(
            {"chrom": "chr11", "start": 5220000, "end": 5260000, "assembly": "GRCh38"}
        )


def test_nearby_genes_key_is_always_present():
    rows = _run()["data"]
    assert all("nearby_genes" in r for r in rows), (
        "nearby_genes dropped; a locus scan gave no link from a cCRE to the "
        "gene it acts near"
    )


def test_nearby_genes_carries_the_hbb_genes():
    by_acc = {r["accession"]: r for r in _run()["data"]}
    assert by_acc["EH38E2941857"]["nearby_genes"] == ["HBB", "SSU72P3", "HBD"]


def test_no_reported_genes_is_empty_list_not_missing():
    by_acc = {r["accession"]: r for r in _run()["data"]}
    assert by_acc["EH38E1516950"]["nearby_genes"] == []


def test_output_matches_return_schema():
    """The widened rows still validate against the declared return_schema."""
    schema = _region_config()["return_schema"]
    validate(instance=_run()["data"], schema=schema)
