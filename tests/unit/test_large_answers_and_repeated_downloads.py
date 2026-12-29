"""Slow, very large or silently empty answers of the shard-12 tools.

Measured live: every further page of ENCORI's PTBP1 targets repeated a 16 MB, 110 s
download; BMRB sent 27852 rows (1.9 MB) for one atom and refused its own shift_low;
100 GO annotation rows were 1.1 MB, 95% of it ancestor terms; an ID in gene_id
matched nothing; dynamic_package_discovery never found a package.
"""

import json
import time
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

import tooluniverse
from tooluniverse import (
    bmrb_tool,
    chem_tool,
    chipatlas_tool,
    encori_tool,
    gene_ontology_tool,
    kegg_ext_tool,
    lovd_tool,
    ncbi_nucleotide_tool,
    package_discovery_tool,
    response_cache,
    sgd_tool,
)
from tooluniverse.compound_catalog import _LoadedCatalog
from tooluniverse.compound_drug_profile_tool import CompoundDrugProfileTool

pytestmark = pytest.mark.unit

DATA = Path(tooluniverse.__file__).parent / "data"


@pytest.fixture(autouse=True)
def _nothing_kept():
    response_cache.clear()
    yield
    response_cache.clear()


def _config(file, name):
    return next(c for c in json.loads((DATA / file).read_text()) if c["name"] == name)


class _Response:
    headers = {}

    def __init__(self, body, status=200, url=""):
        self.text = body if isinstance(body, str) else json.dumps(body)
        self.status_code = status
        self.url = url
        self.content = self.text.encode()

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(str(self.status_code), response=self)


def _served(module, *bodies):
    """Patch module.requests.get; returns (context, calls)."""
    calls = []

    def get(url, params=None, **kwargs):
        calls.append((url, params, kwargs))
        body = bodies[min(len(calls), len(bodies)) - 1]
        if isinstance(body, Exception):
            raise body
        return body if isinstance(body, _Response) else _Response(body)

    return patch.object(module.requests, "get", get), calls


# -- one download for all pages ------------------------------------------- #
def _encori(rows):
    header = "RBP\tgeneID\tgeneName\ttotalClipExpNum"
    return "\n".join([header] + [f"PTBP1\tE{i}\tG{i}\t{i}" for i in range(rows)])


def test_a_second_page_does_not_repeat_a_large_download():
    tool = encori_tool.ENCORITool(
        _config("encori_tools.json", "ENCORI_get_RBP_targets")
    )
    ctx, calls = _served(encori_tool, _encori(40_000))
    with ctx:
        first = tool.run({"rbp": "PTBP1", "limit": 2})
        second = tool.run({"rbp": "PTBP1", "limit": 2, "offset": 2})
        assert len(calls) == 1
        tool.run({"rbp": "ELAVL1", "limit": 2})
    assert len(calls) == 2
    assert [r["gene"] for r in first["data"] + second["data"]] == [
        "G39999",
        "G39998",
        "G39997",
        "G39996",
    ]


def test_small_answers_and_failures_are_not_kept():
    tool = encori_tool.ENCORITool(
        _config("encori_tools.json", "ENCORI_get_RBP_targets")
    )
    ctx, calls = _served(
        encori_tool,
        requests.exceptions.ChunkedEncodingError("Response ended prematurely"),
        _Response("x" * 600_000, status=503),
        _encori(3),
        _encori(3),
    )
    with ctx:
        answers = [tool.run({"rbp": "PTBP1"}) for _ in range(4)]
    assert len(calls) == 4
    assert "ask for less" in answers[0]["error"]
    assert "503" in answers[1]["error"]
    assert answers[2]["status"] == answers[3]["status"] == "success"


def test_the_kept_downloads_stay_within_the_memory_bound(monkeypatch):
    monkeypatch.setattr(response_cache, "MIN_CHARS", 1)
    monkeypatch.setattr(response_cache, "MAX_BYTES", 40)
    for i in range(50):
        response_cache.cached_text(f"u{i}", None, lambda: "abc")
    assert sum(len(e[1]) for e in response_cache._entries.values()) <= 40
    assert ("u49", ()) in response_cache._entries


def test_a_kept_download_expires(monkeypatch):
    monkeypatch.setattr(response_cache, "MIN_CHARS", 1)
    monkeypatch.setattr(response_cache, "TTL_SECONDS", 0.0)
    fetched = []
    for _ in range(2):
        response_cache.cached_text("u", None, lambda: fetched.append(1) or "abc")
    assert len(fetched) == 2


def test_chip_atlas_reads_the_antigen_list_once():
    tool = chipatlas_tool.ChIPAtlasTool({"name": "x", "parameter": {}})
    line = "hg38\tTFs\t{}\t1\tSRX1\n"
    ctx, calls = _served(
        chipatlas_tool, "".join(line.format(f"A{i}") for i in range(30_000))
    )
    with ctx:
        for name in ("A7", "A8"):
            out = tool.run(
                {"operation": "search_datasets", "antigen": name, "genome": "hg38"}
            )
            assert out["data"]["num_results"] > 0
    assert len(calls) == 1


def test_a_chip_atlas_table_that_does_not_exist_is_named():
    tool = chipatlas_tool.ChIPAtlasTool({"name": "x", "parameter": {}})
    for args in (
        {"operation": "get_target_genes", "antigen": "NOPE"},
        {
            "operation": "get_colocalization",
            "antigen": "NOPE",
            "cell_type_class": "Blood",
        },
    ):
        ctx, _ = _served(chipatlas_tool, _Response("", status=404))
        with ctx:
            out = tool.run(args)
        assert out["status"] == "error" and "NOPE" in out["error"], out


def test_a_web_page_is_not_an_empty_table():
    page = _Response("<!DOCTYPE html><html>Down for maintenance</html>")
    ctx, _ = _served(chipatlas_tool, page)
    with ctx:
        out = chipatlas_tool.ChIPAtlasTool({"name": "x", "parameter": {}}).run(
            {"operation": "search_datasets", "antigen": "CTCF", "genome": "hg38"}
        )
    assert out["status"] == "error" and "web page" in str(out)
    ctx, _ = _served(kegg_ext_tool, page)
    with ctx:
        out = kegg_ext_tool.KEGGExtTool({"fields": {"endpoint": "list_brite"}}).run({})
    assert out["status"] == "error" and "web page" in str(out)


def test_sgd_regulation_is_downloaded_once():
    tool = sgd_tool.SGDTool(_config("sgd_tools.json", "SGD_get_regulation"))
    rows = [{"locus1": {"display_name": f"R{i}" * 20}} for i in range(12_000)]
    ctx, calls = _served(sgd_tool, rows)
    with ctx:
        tool.run({"sgd_id": "S000000364", "limit": 1})
        out = tool.run({"sgd_id": "S000000364", "limit": 1, "offset": 1})
    assert len(calls) == 1
    assert out["data"][0]["regulator"] == "R1" * 20


# -- answers too large to read --------------------------------------------- #
BMRB = {
    "columns": ["Atom_chem_shift.Entry_ID", "Atom_chem_shift.Val"],
    "data": [["1", 55.0], ["1", 56.0], ["2", 57.0], ["3", 355.0], ["4", None]],
}


def _bmrb(args, body=BMRB):
    tool = bmrb_tool.BMRBChemicalShiftTool(
        _config("bmrb_tools.json", "BMRB_search_chemical_shifts")
    )
    ctx, calls = _served(bmrb_tool, body)
    with ctx:
        return tool.run({"comp_id": "his", "atom_id": "ca", **args}), calls


def test_bmrb_shifts_are_summarised_and_paged():
    out, _ = _bmrb({"limit": 2})
    data = out["data"]
    assert data["columns"] == BMRB["columns"]
    assert data["data"] == [["1", 55.0], ["1", 56.0]]
    assert (data["total"], data["has_more"], data["next_offset"]) == (4, True, 2)
    assert data["summary"]["median"] == 56.5
    assert data["summary"]["entries"] == 3


def test_bmrb_bounds_are_applied_and_not_sent():
    """BMRB answers 400 'Unknown field' to shift_low."""
    out, calls = _bmrb({"shift_low": 55.5, "shift_high": 60})
    assert [r[1] for r in out["data"]["data"]] == [56.0, 57.0]
    assert calls[0][1] == {"comp_id": "HIS", "atom_id": "CA"}


def test_bmrb_sends_the_window_it_does_accept():
    """shift/threshold narrow the archive at BMRB, before the download."""
    out, calls = _bmrb({"shift": 56, "threshold": 1})
    assert calls[0][1] == {
        "comp_id": "HIS",
        "atom_id": "CA",
        "shift": 56.0,
        "threshold": 1.0,
    }
    assert "shift_bounds_applied_here" not in out["data"]


def test_bmrb_says_which_bounds_it_applied_itself():
    out, _ = _bmrb({"shift_low": 55.5, "shift_high": 60})
    applied = out["data"]["shift_bounds_applied_here"]
    assert (applied["rows_before"], applied["rows_after"]) == (4, 2)
    assert applied["shift_low"] == 55.5 and applied["shift_high"] == 60.0


def test_bmrb_without_any_shift_is_an_error():
    out, _ = _bmrb({}, {"columns": BMRB["columns"], "data": []})
    assert out["status"] == "error" and "HIS" in out["error"]


GO_ROW = {
    "bioentity": "UniProtKB:P04637",
    "annotation_class": "GO:0006915",
    "qualifier": ["not"],
    "isa_partof_closure": ["GO:1"] * 50,
    "taxon_closure_map": "{}",
    "reference_searchable": ["PMID:1"],
}


@pytest.mark.parametrize(
    "gene_id,asked",
    [
        ("TP53", 'bioentity_label:"TP53"'),
        ("P04637", 'bioentity:"UniProtKB:P04637"'),
        ("SGD:S000000364", 'bioentity:"SGD:S000000364"'),
        ("CDK2", 'bioentity_label:"CDK2"'),
        ("MGI:98834", 'bioentity:"MGI:MGI:98834"'),
        # Gene symbols with the form of a UniProt accession.
        ("P2RY12", 'bioentity:"UniProtKB:P2RY12" OR bioentity_label:"P2RY12"'),
        ("B3GNT2", 'OR bioentity_label:"B3GNT2"'),
    ],
)
def test_go_annotations_accept_the_ids_they_promise(gene_id, asked):
    tool = gene_ontology_tool.GeneOntologyTool(
        _config("gene_ontology_tools.json", "GO_get_annotations_for_gene")
    )
    ctx, calls = _served(
        gene_ontology_tool,
        {"response": {"docs": [GO_ROW], "numFound": 1, "start": 0}},
    )
    with ctx:
        out = tool.run({"gene_id": gene_id})
        full = tool.run({"gene_id": gene_id, "include_closures": True})
    assert asked in requests.utils.unquote(calls[0][0])
    assert out["data"] == [
        {k: GO_ROW[k] for k in ("bioentity", "annotation_class", "qualifier")}
    ]
    assert "isa_partof_closure" in out["metadata"]["omitted_fields"]
    assert full["data"] == [GO_ROW]


def test_go_tools_do_not_start_at_a_redirect():
    text = (DATA / "gene_ontology_tools.json").read_text()
    assert "golr-aux" not in text and "http://api." not in text


BRITE = {
    "name": "ko01000",
    "children": [
        {
            "name": "2. Transferases",
            "children": [
                {"name": "2.7.11 kinases", "children": [{"name": "a"}, {"name": "b"}]},
                {"name": "2.7.12 dual", "children": [{"name": "c"}]},
            ],
        }
    ],
}


def _brite(args):
    tool = kegg_ext_tool.KEGGExtTool(
        _config("kegg_brite_tools.json", "KEGG_get_brite_hierarchy")
    )
    ctx, _ = _served(kegg_ext_tool, BRITE)
    with ctx:
        return tool.run({"hierarchy_id": "ko01000", **args})


def test_a_brite_tree_can_be_read_level_by_level():
    assert _brite({})["data"] == BRITE
    top = _brite({"max_depth": 1})["data"]
    assert top["children"] == [{"name": "2. Transferases", "hidden_children": 2}]
    branch = _brite({"branch": "2.7.11"})["data"]
    assert [c["name"] for c in branch["children"]] == ["2.7.11 kinases"]
    assert len(branch["children"][0]["children"]) == 2
    assert _brite({"branch": "9.9"})["status"] == "error"


def _ncbi(name):
    return ncbi_nucleotide_tool.NCBINucleotideSearchTool(
        _config("ncbi_nucleotide_tools.json", name)
    )


def test_a_region_of_a_genome_can_be_asked_for():
    tool = _ncbi("NCBI_get_sequence")
    asked = []

    def request(_path, params):
        asked.append(params)
        return {"status": "success", "data": ">x\nACGT\n", "url": "u"}

    with patch.object(tool, "_make_request", request):
        args = {"operation": "fetch_sequence", "accession": "U00096"}
        tool.run(dict(args))
        out = tool.run({**args, "start": 337, "stop": 400, "strand": "minus"})
        bad = tool.run({**args, "start": 9, "stop": 3})
    assert "seq_start" not in asked[0]
    assert (asked[1]["seq_start"], asked[1]["seq_stop"], asked[1]["strand"]) == (
        337,
        400,
        2,
    )
    assert out["region"]["seq_start"] == 337
    assert bad["status"] == "error" and len(asked) == 2


def test_a_free_query_is_not_dropped_when_a_filter_is_given():
    term = _ncbi("NCBI_search_nucleotide")._build_search_term(
        {"organism": "Homo sapiens", "query": "TP53 isoform"}
    )
    assert term == "(Homo sapiens[Organism]) AND (TP53 isoform)"


def test_go_term_details_carry_the_definition():
    tool = gene_ontology_tool.GeneOntologyTool(
        _config("gene_ontology_tools.json", "GO_get_term_details")
    )
    term = {"goid": "GO:0006915", "definition": "A programmed cell death process"}
    ctx, calls = _served(gene_ontology_tool, [{"bioentity_label": "Rb1cc1"}], term)
    with ctx:
        out = tool.run({"id": "GO:0006915"})
    assert calls[1][0].endswith("/ontology/term/GO%3A0006915")
    assert out["definition"] == term["definition"]
    assert out["annotations"] == [{"bioentity_label": "Rb1cc1"}]


def test_a_chembl_record_does_not_wait_for_the_filter_list():
    tool = chem_tool.ChEMBLRESTTool(_config("chembl_tools.json", "ChEMBL_get_molecule"))
    args = {"chembl_id": "CHEMBL25"}
    with patch.object(tool, "_upstream_filter_fields", side_effect=AssertionError):
        url = tool._build_url(args)
        assert tool._inert_filters(tool._build_params(args), url) == []


# -- failures that read as an answer ---------------------------------------- #
def _discover(search, pypi):
    tool = package_discovery_tool.DynamicPackageDiscovery({"name": "x"})
    with (
        patch.object(tool.web_search_tool, "run", lambda _args: search),
        patch.object(tool.session, "get", lambda *a, **k: pypi),
    ):
        return tool.run({"requirements": "read BAM files"})


FOUND = {
    "status": "success",
    "data": {
        "results": [
            {"url": "https://pypi.org/project/pysam/", "title": "pysam"},
            {"url": "https://pypi.org/project/pysam/0.22/", "title": "pysam"},
        ]
    },
}
PYSAM = _Response({"info": {"version": "0.22", "project_urls": None}})


def test_a_backend_that_ignores_site_queries_is_asked_without_it():
    tool = package_discovery_tool.DynamicPackageDiscovery({"name": "x"})
    empty = {"status": "success", "data": {"results": []}}
    with (
        patch.object(
            tool.web_search_tool,
            "run",
            lambda args: empty if "site:" in args["query"] else FOUND,
        ),
        patch.object(tool.session, "get", lambda *a, **k: PYSAM),
    ):
        out = tool.run({"requirements": "read BAM files"})
    assert out["data"]["recommendation"]["name"] == "pysam"


def test_a_package_the_search_finds_is_returned():
    out = _discover(FOUND, PYSAM)
    assert out["data"]["recommendation"]["name"] == "pysam"
    assert len(out["data"]["candidates"]) == 1


@pytest.mark.parametrize(
    "search,pypi",
    [
        ({"status": "error", "error": "no network"}, PYSAM),
        (
            {
                "status": "success",
                "warning": "no network",
                "data": {"results": [], "all_providers_failed": True},
            },
            PYSAM,
        ),
        (FOUND, _Response({}, status=500)),
    ],
)
def test_a_search_that_did_not_run_is_not_no_packages(search, pypi):
    out = _discover(search, pypi)
    assert out["status"] == "error"
    assert "no network" in out["error"] or "500" in out["error"]


def test_lovd_says_that_the_address_is_blocked():
    tool = lovd_tool.LOVDTool(_config("lovd_tools.json", "LOVD_get_gene"))
    ctx, calls = _served(
        lovd_tool,
        _Response("", status=403, url="https://www.lovd.nl/403_abuse.php"),
    )
    with ctx:
        out = tool.run({"gene_symbol": "TP53"})
    assert out["status"] == "error" and "network address" in out["error"]
    assert "ToolUniverse" in calls[0][2]["headers"]["User-Agent"]


# -- one profile, several services ------------------------------------------ #
def test_the_drug_profile_asks_independent_services_together():
    class Running:
        hooks_enabled = False
        _excluded_api_key_tools = {}
        all_tool_dict = {}
        active = peak = 0

        def run_one_function(self, call):
            Running.active += 1
            Running.peak = max(Running.peak, Running.active)
            time.sleep(0.05)
            Running.active -= 1
            if call["name"] == "OpenTargets_get_drug_chembId_by_generic_name":
                hits = [{"id": "CHEMBL25", "name": "ASPIRIN"}]
                return {"status": "success", "data": {"search": {"hits": hits}}}
            if call["name"] == "PubChem_get_CID_by_compound_name":
                cids = {"IdentifierList": {"CID": [2244]}}
                return {"status": "success", "data": cids}
            return {"status": "success", "data": {}}

    tool = CompoundDrugProfileTool({"name": "gather_drug_profile", "parameter": {}})
    with patch(
        "tooluniverse.compound_drug_profile_tool.loaded_catalog",
        return_value=Running(),
    ):
        out = tool.run({"drug": "aspirin"})
    assert out["status"] == "success", out
    assert out["data"]["query"]["chembl_id"] == "CHEMBL25"
    assert Running.peak >= 3


def test_two_threads_load_the_catalog_once():
    from concurrent.futures import ThreadPoolExecutor

    class Bare:
        all_tool_dict = {}
        _excluded_api_key_tools = {}

    class Full:
        def run_one_function(self, call):
            return call["name"]

    loads = []

    def fresh():
        loads.append(1)
        time.sleep(0.05)
        return Full()

    catalog = _LoadedCatalog(Bare())
    with patch("tooluniverse.compound_catalog._fresh", fresh):
        with ThreadPoolExecutor(4) as pool:
            names = list(
                pool.map(lambda n: catalog.run_one_function({"name": n}), "abcd")
            )
    assert names == list("abcd") and len(loads) == 1
