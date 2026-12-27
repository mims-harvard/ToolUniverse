"""A declared filter must be applied, and one bad candidate must not kill a search.

MIBiG_list_clusters declared `search_term` and ignored it: the whole 880 kB
catalogue came back whatever was asked. Harmonizome_search resolved every
suggestion the service offered, one request each, and abandoned the whole
search when one of them was not a legal URL path segment.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse import harmonizome_tool, mibig_tool
from tooluniverse.harmonizome_tool import HarmonizomeTool
from tooluniverse.mibig_tool import MIBiGRepositoryTool

DATA = Path(__file__).parents[2] / "src/tooluniverse/data"


def config(filename, name):
    for entry in json.loads((DATA / filename).read_text()):
        if entry["name"] == name:
            return entry
    raise AssertionError(name)


class Reply:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status
        self.text = json.dumps(payload) if not isinstance(payload, str) else payload

    def raise_for_status(self):
        assert self.status_code < 400, self.status_code

    def json(self):
        if isinstance(self._payload, str):
            raise ValueError("not json")
        return self._payload


REPOSITORY = [
    {
        "accession": "BGC0000055",
        "products": [{"name": "erythromycin A"}],
        "classes": [{"name": "PKS"}],
        "organism": "Saccharopolyspora erythraea NRRL 23338",
    },
    {
        "accession": "BGC0000001",
        "products": [{"name": "abyssomicin C"}],
        "classes": [{"name": "PKS"}],
        "organism": "Verrucosispora maris AB-18-032",
    },
    {
        "accession": "BGC0000296",
        "products": [{"name": "vancomycin"}],
        "classes": [{"name": "NRPS"}],
        "organism": "Amycolatopsis orientalis",
    },
]


def list_clusters(**arguments):
    tool = MIBiGRepositoryTool(config("mibig_tools.json", "MIBiG_list_clusters"))
    with patch.object(mibig_tool.requests, "get", lambda *a, **k: Reply(REPOSITORY)):
        return tool.run(arguments)


@pytest.mark.parametrize(
    "term,accessions",
    [
        ("erythromycin", ["BGC0000055"]),
        ("vancomycin", ["BGC0000296"]),
        ("NRPS", ["BGC0000296"]),
        ("Verrucosispora", ["BGC0000001"]),
        ("BGC0000296", ["BGC0000296"]),
    ],
)
def test_search_term_filters_by_product_class_organism_and_accession(term, accessions):
    out = list_clusters(search_term=term)
    assert [row["accession"] for row in out["data"]] == accessions
    assert out["metadata"]["total_results"] == len(accessions)
    assert out["metadata"]["total_in_repository"] == 3


def test_no_search_term_lists_everything_but_still_pages():
    out = list_clusters(limit=2)
    assert len(out["data"]) == 2
    assert (out["metadata"]["has_more"], out["metadata"]["next_offset"]) == (True, 2)
    rest = list_clusters(limit=2, offset=2)
    assert rest["metadata"]["has_more"] is False
    assert rest["metadata"]["total_results"] == 3


def test_a_term_that_matches_nothing_says_how_matching_works():
    out = list_clusters(search_term="aspirin")
    assert out["data"] == [] and out["metadata"]["total_results"] == 0
    assert (
        "accession" in out["metadata"]["note"] or "shorter" in out["metadata"]["note"]
    )


def test_an_error_body_is_not_an_empty_repository():
    tool = MIBiGRepositoryTool(config("mibig_tools.json", "MIBiG_list_clusters"))
    body = {"error": "database unavailable"}
    with patch.object(mibig_tool.requests, "get", lambda *a, **k: Reply(body)):
        assert tool.run({"search_term": "NRPS"})["status"] == "error"


# --- Harmonizome ------------------------------------------------------------

SUGGESTIONS = [
    "cdk5p25induced",
    "Cdk5/p35 complex (Cdk5-Cdk5r1 complex)",
    "CDK5R1",
    "CDK5RAP3",
]

GENES = {
    "CDK5": {"symbol": "CDK5", "name": "cyclin-dependent kinase 5"},
    "CDK5R1": {"symbol": "CDK5R1", "name": "cyclin dependent kinase 5 regulatory 1"},
    "CDK5RAP3": {"symbol": "CDK5RAP3", "name": "CDK5 regulatory subunit 3"},
}


def harmonizome_search(name="Harmonizome_search", **arguments):
    tool = HarmonizomeTool(config("harmonizome_tools.json", name))
    asked = []

    def get(url, params=None, timeout=None):
        if url.endswith("/suggest"):
            return Reply(SUGGESTIONS)
        term = url.rsplit("/gene/", 1)[1]
        asked.append(term)
        if "%2F" in term:
            # Tomcat refuses an encoded slash before Harmonizome sees it.
            return Reply("<html>HTTP Status 400</html>", status=400)
        if term in GENES:
            return Reply(GENES[term])
        return Reply({"status": 400, "message": "Bad request."})

    with patch.object(harmonizome_tool.requests, "get", get):
        return tool.run(arguments), asked


def test_a_suggestion_that_is_not_a_path_segment_does_not_abort_the_search():
    out, _ = harmonizome_search(query="CDK5", limit=5)
    assert out["status"] == "success", out
    assert [row["symbol"] for row in out["data"]] == ["CDK5", "CDK5R1", "CDK5RAP3"]
    assert out["metadata"]["rejected_non_gene_suggestions"] >= 1


def test_symbol_shaped_suggestions_are_resolved_first():
    out, asked = harmonizome_search(query="CDK5", limit=2)
    # The exact lookup, then the two symbol-shaped suggestions, before any of
    # the free-text ones: each resolution is an upstream request of about a
    # second.
    assert asked[:3] == ["CDK5", "CDK5R1", "CDK5RAP3"]
    assert out["metadata"]["symbol_shaped_suggestions"] == 2


def test_a_descriptive_query_stops_instead_of_walking_every_suggestion():
    many = [f"kinase token {i}" for i in range(40)]
    tool = HarmonizomeTool(config("harmonizome_tools.json", "Harmonizome_search_genes"))
    asked = []

    def get(url, params=None, timeout=None):
        if url.endswith("/suggest"):
            return Reply(many)
        asked.append(url)
        return Reply({"status": 400, "message": "Bad request."}, status=400)

    with patch.object(harmonizome_tool.requests, "get", get):
        out = tool.run({"query": "kinase", "limit": 5})
    # Including the exact lookup for the query itself, which Harmonizome also
    # refuses with HTTP 400 when it is not a legal path segment.
    assert out["status"] == "success", out
    assert out["data"] == []
    assert len(asked) <= 7, asked
    assert out["metadata"]["suggestions_not_examined"] > 0
