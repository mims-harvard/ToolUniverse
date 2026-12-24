"""KEGG is asked once for all pathways, and once for up to ten compounds."""

from types import SimpleNamespace

import pytest

from tooluniverse import metaboanalyst_tool
from tooluniverse.metaboanalyst_tool import MetaboAnalystTool, _enrichment_p

COMPOUNDS = {f"C{i:05d}": f"compound {i}" for i in range(1, 13)}
ANSWERS = {
    "list/pathway/hsa": "\n".join(
        f"hsa{i:05d}\tPathway {i} - Homo sapiens (human)" for i in (10, 20, 30, 4010)
    ),
    "link/compound/pathway": "path:map00010\tcpd:C00001\npath:map00010\tcpd:C00002\n"
    "path:map00020\tcpd:C00002\npath:map00020\tcpd:C00003\n",
}


@pytest.fixture
def asked(monkeypatch):
    urls = []

    def get(url, timeout=None):
        path = url.split("rest.kegg.jp/")[1]
        urls.append(path)
        if path.startswith("find/compound/"):
            name = path.rsplit("/", 1)[1].replace("%20", " ")
            text = "".join(f"cpd:{c}\t{n}\n" for c, n in COMPOUNDS.items() if n == name)
        elif path.startswith("get/"):
            ids = path[4:].split("+")
            assert len(ids) <= 10  # KEGG ignores the rest
            text = "".join(
                f"ENTRY       {c}      Compound\nNAME        {COMPOUNDS[c]}\n"
                f"FORMULA     H{int(c[1:])}\nDBLINKS     PubChem: {int(c[1:])}\n"
                f"            ChEBI: 9{int(c[1:])}\n///\n"
                for c in ids
            )
        else:
            text = ANSWERS.get(path, "")
        return SimpleNamespace(status_code=200 if text else 400, text=text)

    monkeypatch.setattr(metaboanalyst_tool.requests, "get", get)
    return urls


def run(endpoint, **arguments):
    tool = MetaboAnalystTool(
        {
            "name": "x",
            "type": "MetaboAnalystTool",
            "parameter": {},
            "fields": {"endpoint": endpoint},
        }
    )
    return tool.run(arguments)


def test_enrichment_asks_once_for_all_pathways(asked):
    result = run("pathway_enrichment", metabolites=["compound 2", "compound 3"])

    assert asked.count("link/compound/pathway") == 1
    assert len(asked) == 4  # two names, the pathway list, the pathway compounds
    assert result["metadata"]["background_size"] == 3
    hits = {r["pathway_id"]: r["hit_metabolites"] for r in result["data"]}
    assert hits == {"hsa00010": ["C00002"], "hsa00020": ["C00002", "C00003"]}


def test_library_counts_come_from_the_same_request(asked):
    result = run("get_pathway_library")

    assert len(asked) == 2
    counts = {r["pathway_id"]: r["compound_count"] for r in result["data"]}
    assert counts == {"hsa00010": 2, "hsa00020": 2, "hsa00030": 0, "hsa04010": 0}


@pytest.mark.parametrize("endpoint", ["pathway_enrichment", "get_pathway_library"])
def test_a_refused_request_is_an_error_not_empty_pathways(asked, monkeypatch, endpoint):
    monkeypatch.delitem(ANSWERS, "link/compound/pathway")

    result = run(endpoint, metabolites=["compound 2"])

    assert result["status"] == "error"
    assert "KEGG" in result["error"]


def test_twelve_names_need_two_detail_requests(asked):
    result = run("name_to_id", metabolites=[*COMPOUNDS.values(), "unknown"])

    assert sum(path.startswith("get/") for path in asked) == 2
    assert [r["formula"] for r in result["data"]] == [
        *(f"H{i}" for i in range(1, 13)),
        None,
    ]
    assert result["data"][11]["chebi_id"] == "912"


@pytest.mark.parametrize(
    "hits,background,set_size,query_size",
    [(1, 150, 11, 5), (4, 5800, 20, 4), (3, 5800, 3290, 9), (25, 5800, 60, 200)],
)
def test_p_values_equal_scipy(hits, background, set_size, query_size):
    stats = pytest.importorskip("scipy.stats")
    expected = stats.hypergeom.sf(hits - 1, background, set_size, query_size)

    assert _enrichment_p(hits, background, set_size, query_size) == pytest.approx(
        expected, rel=1e-8
    )


def test_only_the_query_compounds_in_the_background_count_as_the_draw(asked):
    """A compound in no metabolic pathway cannot be drawn from the background.

    KEGG holds compounds that sit in no pathway, so a resolved query compound
    is not necessarily in the background the test draws from. Counting it in
    the query size overstated the draw and inflated every p-value of the call:
    for a 28-metabolite plasma panel one compound (carnitine, C00318) is
    outside the 6326-compound background, which moved a pathway's p from
    8.1e-07 to 1.0e-06.
    """
    result = run(
        "pathway_enrichment",
        metabolites=["compound 2", "compound 3", "compound 5"],
    )

    meta = result["metadata"]
    assert meta["resolved_count"] == 3
    assert meta["background_size"] == 3
    assert meta["query_in_background"] == 2
    assert meta["query_outside_background"] == ["C00005"]
    # Two drawn from three, both in hsa00020: the whole background would be
    # certain, so the p-value is the one for a draw of two, not of three.
    hsa20 = next(r for r in result["data"] if r["pathway_id"] == "hsa00020")
    assert hsa20["p_value"] == pytest.approx(_enrichment_p(2, 3, 2, 2))
