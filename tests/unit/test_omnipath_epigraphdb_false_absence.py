"""OmniPath and EpiGraphDB answers that were empty, cut or signed wrongly."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse import epigraphdb_tool
from tooluniverse.epigraphdb_tool import EpiGraphDBTool
from tooluniverse.omnipath_tool import OmniPathTool

DATA = Path(__file__).parents[2] / "src/tooluniverse/data"


def omnipath(name, rows, **arguments):
    """Run an OmniPath tool over ``rows`` (a list, or a function of the query)."""
    configs = json.loads((DATA / "omnipath_tools.json").read_text())
    tool = OmniPathTool(next(t for t in configs if t["name"] == name))
    sent = []

    def request(path, params):
        sent.append((path, dict(params)))
        return rows(path, params) if callable(rows) else list(rows)

    with patch.object(tool, "_make_request", side_effect=request):
        return tool.run(arguments), sent


@pytest.mark.parametrize(
    "given, organism, sent",
    [
        ("EGFR", 10090, "EGFR,Egfr"),
        ("EGFR", 10116, "EGFR,Egfr"),
        ("egfr", None, "egfr,EGFR"),
        ("C1orf112", 9606, "C1orf112,C1ORF112"),
        ("P00533", 10090, "P00533"),
        ("Q9Y6K9-2,Tp53", 10090, "Q9Y6K9-2,Tp53"),
        ("COMPLEX:P01137_P37173", None, "COMPLEX:P01137_P37173"),
    ],
)
def test_symbols_are_also_sent_in_the_casing_of_the_species(given, organism, sent):
    _, calls = omnipath(
        "OmniPath_get_signaling_interactions", [], partners=given, organisms=organism
    )
    assert calls[0][1]["partners"] == sent


def test_limit_keeps_the_best_curated_and_reports_the_total():
    rows = [{"source": str(i), "curation_effort": i} for i in range(10)]
    out, calls = omnipath(
        "OmniPath_get_signaling_interactions", rows, partners="EGFR", limit=2
    )
    assert "limit" not in calls[0][1]
    assert [r["curation_effort"] for r in out["data"]] == [9, 8]
    assert out["metadata"]["total_interactions"] == 10
    assert out["metadata"]["truncated"] is True


def test_intercell_limit_says_when_more_rows_exist():
    def rows(path, params):
        return [{"uniprot": str(i)} for i in range(int(params["limit"]))]

    out, _ = omnipath(
        "OmniPath_get_intercell_roles", rows, categories="ligand", limit=5
    )
    assert len(out["data"]) == 5
    assert out["metadata"]["truncated"] is True
    assert out["metadata"]["total_annotations"] is None


@pytest.mark.parametrize(
    "stim, inhib, cons_stim, cons_inhib, mor",
    [
        (1, 0, 0, 0, 1),
        (0, 1, 0, 0, -1),
        (1, 1, 0, 1, -1),  # MYC -> CDKN1A
        (1, 1, 1, 0, 1),
        (1, 1, 0, 0, 0),
        (1, 1, 1, 1, 0),
        (0, 0, 0, 0, 0),
    ],
)
def test_regulon_sign_follows_the_consensus(stim, inhib, cons_stim, cons_inhib, mor):
    row = {
        "is_stimulation": stim,
        "is_inhibition": inhib,
        "consensus_stimulation": cons_stim,
        "consensus_inhibition": cons_inhib,
    }
    out, _ = omnipath("OmniPath_get_dorothea_regulon", [row], tf_gene="MYC")
    assert out["data"][0]["mor"] == mor


def test_every_annotation_of_a_member_is_returned():
    rows = [
        {
            "uniprot": "P16220",
            "genesymbol": "CREB1",
            "label": "pathway",
            "value": v,
            "record_id": i,
        }
        for i, v in enumerate(["TGF", "WNT"])
    ] + [
        {
            "uniprot": "P1",
            "genesymbol": "A",
            "label": label,
            "value": "x",
            "record_id": 9,
        }
        for label in ("tier", "role")
    ]
    out, _ = omnipath("OmniPath_get_annotation_resource_geneset", rows, resource="S")
    creb1, single = out["data"]
    assert creb1["annotation_records"] == [{"pathway": "TGF"}, {"pathway": "WNT"}]
    assert single["annotations"] == {"tier": "x", "role": "x"}
    assert "annotation_records" not in single


def test_complexes_take_gene_symbols():
    def rows(path, params):
        if path == "annotations/":
            known = "TGFB1" in params["proteins"].split(",")
            row = {"genesymbol": "TGFB1", "uniprot": "P01137", "entity_type": "protein"}
            return [row] if known else []
        assert params["proteins"] == "P01137"
        return [{"name": "c"}]

    out, _ = omnipath("OmniPath_get_complexes", rows, proteins="tgfb1")
    assert out["metadata"]["total_complexes"] == 1
    out, _ = omnipath("OmniPath_get_complexes", rows, proteins="NOPE")
    assert out["status"] == "error" and "NOPE" in out["error"]


def test_every_protein_of_a_gene_symbol_is_searched():
    """CDKN2A encodes two proteins; mixed-case symbols are not called unknown."""

    def rows(path, params):
        if path == "annotations/":
            pairs = [("CDKN2A", "P42771"), ("CDKN2A", "Q8N726"), ("C1orf112", "Q9NSG2")]
            return [
                {"genesymbol": s, "uniprot": u, "entity_type": "protein"}
                for s, u in pairs
                for _ in range(2)
            ]
        return [{"name": accession} for accession in params["proteins"].split(",")]

    out, _ = omnipath("OmniPath_get_complexes", rows, proteins="CDKN2A,C1orf112")
    assert [c["name"] for c in out["data"]] == ["P42771", "Q8N726", "Q9NSG2"]
    symbols = out["metadata"]["resolved_gene_symbols"]
    assert symbols["CDKN2A"] == ["P42771", "Q8N726"]
    assert "unresolved_gene_symbols" not in out["metadata"]


class Reply:
    def __init__(self, results):
        self.results = results

    def raise_for_status(self):
        pass

    def json(self):
        return {"results": self.results}


def epigraphdb(name, answer, **arguments):
    configs = json.loads((DATA / "epigraphdb_tools.json").read_text())
    tool = EpiGraphDBTool(next(t for t in configs if t["name"] == name))

    def get(url, params=None, timeout=None, headers=None):
        return Reply(answer(params))

    with patch.object(epigraphdb_tool.requests, "get", get):
        out = tool.run(arguments)
    assert out["status"] == "success", out
    return out


def _correlations(params):
    """EpiGraphDB keeps |rg| above cor_coef_threshold, 0.8 when not told."""
    cut = float(params.get("cor_coef_threshold", 0.8))
    if params["trait"] != "Waist circumference":
        return []
    return [
        {"trait": {"trait": params["trait"]}, "gc": {"rg": rg, "p": p}}
        for rg, p in ((0.95, 0.0), (0.4, 0.001), (-0.6, 0.001), (0.1, 0.6))
        if abs(rg) > cut
    ]


def test_weaker_and_negative_genetic_correlations_can_be_asked_for():
    name = "EpiGraphDB_get_genetic_correlations"
    trait = "Waist circumference"
    out = epigraphdb(name, _correlations, trait=trait)
    assert [c["rg"] for c in out["data"]["correlations"]] == [0.95]
    out = epigraphdb(name, _correlations, trait=trait, min_abs_rg=0)
    assert [c["rg"] for c in out["data"]["correlations"]] == [0.95, 0.4, -0.6]
    out = epigraphdb(name, _correlations, trait=trait, min_abs_rg=0.99)
    assert out["data"]["total_count"] == 0 and "4 weaker" in out["metadata"]["note"]


def test_correlations_removed_by_the_p_value_are_not_called_absent():
    """|rg| 0.95 with p 0.0 is above any cut-off but p <= -1 removes it."""
    out = epigraphdb(
        "EpiGraphDB_get_genetic_correlations",
        _correlations,
        trait="Waist circumference",
        min_abs_rg=0.3,
        pval_threshold=-1,
    )
    assert out["data"]["total_count"] == 0
    assert out["metadata"]["removed_by_pval_threshold"] == 3
    assert "higher pval_threshold" in out["metadata"]["note"]


def test_drugs_for_a_trait_do_not_depend_on_its_casing():
    def answer(params):
        if params["trait"] != "Body mass index":
            return []
        return [{"drug": {"label": "D"}, "trait": {"trait": params["trait"]}}]

    name = "EpiGraphDB_get_drugs_for_trait"
    out = epigraphdb(name, answer, trait="body mass index")
    assert out["data"]["unique_drug_count"] == 1
    out = epigraphdb(name, answer, trait="nothing")
    assert "exact GWAS trait labels" in out["metadata"]["note"]


def test_gwas_search_asks_for_studies_only():
    def answer(params):
        kinds = params.get("include_meta_nodes")
        nodes = [("Efo", 5), ("Gwas", 30)]
        rows = [{"id": k, "meta_node": k} for k, n in nodes for _ in range(n)]
        rows = [r for r in rows if not kinds or r["meta_node"] == kinds]
        return {"results": rows[: params.get("limit", 50)]}

    name = "EpiGraphDB_search_opengwas"
    assert epigraphdb(name, answer, query="asthma")["data"]["total_found"] == 10
    out = epigraphdb(name, answer, query="asthma", top_n=30)
    assert out["data"]["total_found"] == 30


def test_efo_term_lists_every_gwas_mapped_to_it():
    def answer(params):
        return [{"efo": {"id": "E"}, "gwas": {"id": g}} for g in ("g1", "g2")]

    out = epigraphdb("EpiGraphDB_map_gwas_to_efo", answer, trait="t")
    entry = out["data"]["efo_mappings"][0]
    assert entry["gwas_id"] == "g1"
    assert [g["gwas_id"] for g in entry["gwas_studies"]] == ["g1", "g2"]


def test_gene_drug_lookup_accepts_a_lower_case_symbol():
    def answer(params):
        return [{"drug": {"label": "D"}}] if params["gene_name"] == "TP53" else []

    name = "EpiGraphDB_get_gene_drug_associations"
    assert epigraphdb(name, answer, gene_name="tp53")["data"]["total_count"] == 1
