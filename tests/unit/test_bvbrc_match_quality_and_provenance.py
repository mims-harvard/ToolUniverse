"""Regression guard: BV-BRC search tools dropped the substance of their records.

Two hand-written `select(...)` projections omitted fields that are the point
of the tool, so BV-BRC never returned them (selection is server-side):

* BVBRC_search_specialty_genes: a specialty gene is *called by homology*, and
  `identity`, `e_value`, `query_coverage`, `subject_coverage` are how good
  that call is -- a 100%-identity exact match and a distant homolog read
  identically without them. `evidence` names only the method (BLAST/BLAT).
  `function` carries the specific allele family, richer than `product`.
  Measured live: all four confidence fields populate 200/200 NDARO rows.

* BVBRC_search_amr: `testing_standard` (CLSI/EUCAST) and its year decide how a
  raw MIC maps to resistant/susceptible, and the tool's description promises
  "testing methods" and "evidence"; `pmid` is the citation behind that
  evidence. Measured live on meropenem: testing_standard 74/200, pmid 58/200.

Selection is server-side, so the guard checks the fields are requested in the
query the tool builds (the same seam the sibling
test_bvbrc_specialty_gene_carrying_genome.py uses).
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse.bvbrc_tool import BVBRCTool

pytestmark = pytest.mark.unit

_CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "bvbrc_tools.json"
)


def _tool(name):
    cfg = next(c for c in json.loads(_CONFIG.read_text()) if c["name"] == name)
    return BVBRCTool(cfg)


def _captured_query(name, arguments):
    captured = {}

    def fake_request(core, query):
        captured["core"] = core
        captured["query"] = query
        return [], None

    tool = _tool(name)
    with patch.object(tool, "_make_request_with_total", side_effect=fake_request):
        tool.run(arguments)
    return captured["query"]


@pytest.mark.parametrize(
    "field",
    ["identity", "e_value", "query_coverage", "subject_coverage", "function"],
)
def test_specialty_genes_request_match_quality(field):
    query = _captured_query("BVBRC_search_specialty_genes", {"gene": "blaKPC"})
    assert field in query, (
        f"{field} is the substance of a homology-based specialty-gene call "
        "and must be selected, or BV-BRC never returns it"
    )


@pytest.mark.parametrize("field", ["testing_standard", "testing_standard_year", "pmid"])
def test_amr_requests_standard_and_provenance(field):
    query = _captured_query("BVBRC_search_amr", {"antibiotic": "meropenem"})
    assert field in query, (
        f"{field} interprets the phenotype / cites the evidence the tool "
        "promises and must be selected"
    )


def test_return_schemas_declare_the_new_fields():
    cfg = {c["name"]: c for c in json.loads(_CONFIG.read_text())}

    sp = cfg["BVBRC_search_specialty_genes"]["return_schema"]["oneOf"][0]["items"][
        "properties"
    ]
    for f in ("identity", "e_value", "query_coverage", "subject_coverage", "function"):
        assert f in sp, f"specialty_genes return_schema missing {f}"

    amr = cfg["BVBRC_search_amr"]["return_schema"]["oneOf"][0]["items"]["properties"]
    for f in ("testing_standard", "testing_standard_year", "pmid"):
        assert f in amr, f"amr return_schema missing {f}"
