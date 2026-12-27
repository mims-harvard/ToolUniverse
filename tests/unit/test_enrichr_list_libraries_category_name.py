"""Enrichr_list_libraries resolves the category id and carries the source URL.

Enrichr's datasetStatistics answers each library with a numeric ``categoryId``
and a ``link`` (the library's source/download URL), plus a top-level
``categories`` list mapping each categoryId to a human-readable name
(1 -> "Transcription", 2 -> "Pathways", ...). The wrapper returned the bare
``category_id`` integer and dropped both the name resolver and the link, so a
caller got an opaque id and no provenance. Measured live (2026-12): 230
libraries, 225 with a populated link.

Guard: the resolved category name and the source URL both reach the caller.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tooluniverse.enrichr_ext_tool import EnrichrExtTool

pytestmark = pytest.mark.unit

CONFIG = {
    t["name"]: t
    for t in json.loads(
        (
            Path(__file__).parents[2] / "src/tooluniverse/data/enrichr_ext_tools.json"
        ).read_text()
    )
}["Enrichr_list_libraries"]

_PAYLOAD = {
    "categories": [
        {"categoryId": 1, "name": "Transcription"},
        {"categoryId": 2, "name": "Pathways"},
    ],
    "statistics": [
        {
            "libraryName": "Genome_Browser_PWMs",
            "numTerms": 615,
            "geneCoverage": 13362,
            "genesPerTerm": 275,
            "categoryId": 1,
            "link": "http://hgdownload.cse.ucsc.edu/goldenPath/hg18/database/",
        },
        {
            "libraryName": "KEGG_2021_Human",
            "numTerms": 320,
            "geneCoverage": 8078,
            "genesPerTerm": 92,
            "categoryId": 2,
            "link": "",
        },
    ],
}


def test_list_libraries_resolves_category_name_and_source_url():
    """The resolved category name and the per-library source URL reach the caller."""
    tool = EnrichrExtTool(CONFIG)
    resp = MagicMock()
    resp.json.return_value = _PAYLOAD
    resp.raise_for_status.return_value = None
    tool.session = MagicMock()
    tool.session.get.return_value = resp

    result = tool.run({"operation": "list_libraries"})
    assert result["status"] == "success"
    libs = {lib["library_name"]: lib for lib in result["data"]}

    pwm = libs["Genome_Browser_PWMs"]
    assert pwm["category_id"] == 1
    assert pwm["category_name"] == "Transcription"
    assert (
        pwm["source_url"] == "http://hgdownload.cse.ucsc.edu/goldenPath/hg18/database/"
    )

    kegg = libs["KEGG_2021_Human"]
    assert kegg["category_name"] == "Pathways"
    # An empty link is normalised to null, not an empty string.
    assert kegg["source_url"] is None
