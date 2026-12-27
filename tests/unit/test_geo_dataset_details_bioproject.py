"""GEO_get_dataset_details surfaces the BioProject cross-reference.

GEO's esummary answers `bioproject` (e.g. PRJNA1373229) on every sequencing
series -- the cross-reference into SRA, where the raw reads behind a
methylation/ChIP dataset live. The details tool dropped it, so the "details"
had no route to the underlying data. Measured live (2026-12): bioproject is
populated on every GSE series sampled.

Guard: the BioProject accession reaches the caller, red on origin/main.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.epigenomics_tool import EpigenomicsTool

pytestmark = pytest.mark.unit

CONFIG = {
    t["name"]: t
    for t in json.loads(
        (
            Path(__file__).parents[2] / "src/tooluniverse/data/epigenomics_tools.json"
        ).read_text()
    )
}["GEO_get_dataset_details"]


def test_dataset_details_surface_bioproject():
    """The BioProject accession GEO answers for a series reaches the caller."""
    tool = EpigenomicsTool(CONFIG)
    uid = "200312392"
    esummary = {
        "result": {
            uid: {
                "accession": "GSE312392",
                "title": "FTO m6A in CRC",
                "summary": "...",
                "gdstype": "Expression profiling by high throughput sequencing",
                "gpl": "34281",
                "taxon": "Homo sapiens",
                "n_samples": 12,
                "pdat": "2025-01-01",
                "pubmedids": [],
                "bioproject": "PRJNA1373229",
                "samples": [],
            }
        }
    }
    tool._geo_esummary = lambda ids: esummary
    result = tool.run({"geo_id": uid})
    assert result["status"] == "success"
    assert result["data"]["bioproject"] == "PRJNA1373229"
