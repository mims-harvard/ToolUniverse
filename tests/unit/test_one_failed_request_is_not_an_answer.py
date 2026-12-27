"""Tools that ask several requests for one answer, when one of them fails.

The failed part used to vanish: a variant became "not present", an enrichment
shrank, a value became null, each inside a success.
"""

from unittest.mock import Mock, patch

import pytest
import requests

from tooluniverse import (
    enrichr_tool,
    pepcalc_tool,
    pheweb_phewas_tool,
    rxclass_tool,
)

pytestmark = pytest.mark.unit


def _answer(payload=None, status=200):
    def raise_for_status():
        if status >= 400:
            raise requests.HTTPError(
                f"HTTP {status}", response=Mock(status_code=status)
            )

    return Mock(
        status_code=status,
        ok=status < 400,
        text="x",
        headers={},
        json=lambda: payload,
        raise_for_status=raise_for_status,
    )


# ---- PheWeb -------------------------------------------------------------


def _phewas(statuses):
    tool = pheweb_phewas_tool.PheWebPheWASTool(
        {"name": "BioBankJapan_phewas_by_variant", "fields": {"biobank": "bbj"}}
    )
    answers = iter(statuses)
    with (
        patch.object(
            pheweb_phewas_tool,
            "_resolve_rsid",
            return_value=(["10:1-C-G", "10:1-C-T"], None, {}),
        ),
        patch.object(tool, "_get", side_effect=lambda url: _answer({}, next(answers))),
    ):
        return tool.run({"rsid": "rs7903146"})


def test_an_unchecked_allele_is_not_an_absent_variant():
    result = _phewas([404, 500])
    assert result["status"] == "error"
    assert "unknown" in result["error"]
    assert result["retriable"] is True


def test_a_variant_all_alleles_of_which_were_checked_is_absent():
    result = _phewas([404, 404])
    assert result["status"] == "success"
    assert "not present" in result["metadata"]["note"]


# ---- Genebass -----------------------------------------------------------

PHEWAS = {
    "gene": {},
    "phewas": [
        {"trait_type": "continuous", "phenocode": "30740", "Pvalue_Burden": 1e-20}
    ],
}


def _genebass(tool, phenotypes, **arguments):
    asked = []

    def get(url, **_):
        asked.append(url)
        return phenotypes if url.endswith("/phenotypes") else _answer(PHEWAS)

    with patch.object(pheweb_phewas_tool.requests, "get", side_effect=get):
        return tool.run({"gene": "ENSG00000148737", **arguments}), asked


def test_a_failed_phenotype_list_is_reported_and_asked_for_again():
    tool = pheweb_phewas_tool.GenebassTool({"name": "Genebass"})
    result, _ = _genebass(tool, _answer(status=503))
    assert "case and control counts" in result["metadata"]["warnings"][0]
    listed = _answer(
        [{"trait_type": "continuous", "phenocode": "30740", "description": "Glucose"}]
    )
    result, _ = _genebass(tool, listed)
    assert result["data"]["associations"][0]["description"] == "Glucose"


def test_no_hit_does_not_download_the_phenotype_list():
    tool = pheweb_phewas_tool.GenebassTool({"name": "Genebass"})
    result, asked = _genebass(tool, _answer(status=503), max_pval=1e-50)
    assert result["data"]["associations"] == []
    assert len(asked) == 1


# ---- Pep-Calc -----------------------------------------------------------


def test_a_failed_property_says_why_it_is_null():
    def ask(_requests, _method, url, **_):
        if url.endswith("/iso"):
            return _answer({}, 500)
        return _answer({"seqString": "ACD"})

    with patch.object(pepcalc_tool, "request_with_retry", side_effect=ask):
        result = pepcalc_tool.PepCalcTool({"name": "PepCalc"}).run({"seq": "ACD"})
    assert result["data"]["isoelectricPoint"] is None
    assert result["metadata"]["not_answered"] == {"isoelectricPoint": "HTTP 500"}


# ---- Enrichr ------------------------------------------------------------


def _enrichr(libraries, genes=("TP53", "HER2"), mygene=None, **arguments):
    tool = enrichr_tool.EnrichrTool({"name": "enrichr_gene_enrichment_analysis"})
    sent = {}

    def post(url, **kwargs):
        if "mygene" in url:
            return mygene or _answer(
                [
                    {"query": "TP53", "symbol": "TP53"},
                    {"query": "HER2", "symbol": "ERBB2"},
                    {"query": "NOPE", "notfound": True},
                ]
            )
        sent["genes"] = kwargs["files"]["list"][1].split("\n")
        return Mock(ok=True, text='{"userListId": 1}', raise_for_status=lambda: None)

    def get(url, **_):
        library = url.rsplit("=", 1)[1]
        status, body = libraries[library]
        return Mock(ok=status == 200, status_code=status, text=body)

    with (
        patch.object(enrichr_tool.requests, "post", side_effect=post),
        patch.object(enrichr_tool.requests, "get", side_effect=get),
    ):
        return (
            tool.run({"gene_list": list(genes), "libs": list(libraries), **arguments}),
            sent.get("genes"),
        )


KEGG = '{"KEGG": [[1, "Breast cancer", 4e-7, 59.0, 879.0, ["TP53", "ERBB2"], 3e-5]]}'


def test_enrichment_carries_its_statistics_and_names_what_failed():
    result, sent = _enrichr(
        {"KEGG": (200, KEGG), "GO": (500, ""), "Typo": (200, "{}")},
        genes=("TP53", "HER2", "NOPE"),
    )
    assert sent == ["TP53", "ERBB2", "NOPE"]
    (term,) = result["data"]["enriched_terms"]["KEGG"]
    assert term["p_value"] == 4e-7
    assert term["adjusted_p_value"] == 3e-5
    assert term["overlapping_genes"] == ["TP53", "ERBB2"]
    meta = result["metadata"]
    assert meta["failed_libraries"] == {
        "GO": "HTTP 500",
        "Typo": "Enrichr has no library of this name",
    }
    assert meta["renamed_genes"] == {"HER2": "ERBB2"}
    assert meta["unrecognized_genes"] == ["NOPE"]


def test_enrichment_with_no_library_answering_is_an_error():
    result, _ = _enrichr({"GO": (500, "")})
    assert result["status"] == "error"


def test_genes_are_sent_as_given_when_the_name_service_is_down():
    result, sent = _enrichr({"KEGG": (200, KEGG)}, mygene=_answer(status=500))
    assert sent == ["TP53", "HER2"]
    assert "did not answer" in result["metadata"]["gene_name_check"]


def test_a_long_gene_list_lists_only_direct_connections():
    genes = [f"G{n}" for n in range(16)]
    row = '[1, "Term", 0.1, 1.0, 2.0, ["G0", "G1", "G2"], 0.1]'
    result, _ = _enrichr(
        {"KEGG": (200, '{"KEGG": [' + row + "]}")}, genes=genes, mygene=_answer([])
    )
    paths = [p for ps in result["data"]["connections"].values() for p, _ in ps]
    assert paths == [["G0", "Term"], ["G1", "Term"], ["G2", "Term"]]
    assert "connections_scope" in result["metadata"]


# ---- RxClass ------------------------------------------------------------


def _rxclass(operation, answers, arguments):
    sent = []

    def get(url, params=None, **_):
        sent.append(params)
        return _answer(answers[len(sent) - 1])

    tool = rxclass_tool.RxClassTool({"name": "x", "fields": {"operation": operation}})
    with patch.object(rxclass_tool.requests, "get", side_effect=get):
        return tool.run(arguments), sent


def test_an_unknown_source_is_refused_not_replaced_by_atc():
    result, sent = _rxclass(
        "get_drug_classes", [], {"drug_name": "aspirin", "rela_source": "foo"}
    )
    assert result["status"] == "error"
    assert "FDASPL" in result["error"]
    assert sent == []


@pytest.mark.parametrize(
    "given,asked",
    [("fdaspl", "FDASPL"), ("EPC", "FDASPL"), ("MoA", "DAILYMED"), ("MED-RT", "MEDRT")],
)
def test_other_spellings_of_a_source_are_understood(given, asked):
    _, sent = _rxclass(
        "get_drug_classes", [{}], {"drug_name": "aspirin", "rela_source": given}
    )
    assert sent[0]["relaSource"] == asked


def test_two_relations_to_one_class_are_both_kept():
    def row(rela):
        return {
            "rxclassMinConceptItem": {"classId": "D1"},
            "minConcept": {"rxcui": "1"},
            "rela": rela,
        }

    rows = [row("may_treat"), row("ci_with"), row("may_treat")]
    result, _ = _rxclass(
        "get_drug_classes",
        [{"rxclassDrugInfoList": {"rxclassDrugInfo": rows}}],
        {"drug_name": "x", "rela_source": "MEDRT"},
    )
    assert [c["rela"] for c in result["data"]] == ["may_treat", "ci_with"]


def test_members_are_looked_for_where_the_class_comes_from():
    """The default source is ATC, which holds no member of an EPC class."""
    concept = {"classId": "N0000175605", "className": "Kinase Inhibitor"}
    result, sent = _rxclass(
        "get_class_members",
        [
            {},
            {
                "rxclassMinConceptList": {
                    "rxclassMinConcept": [{**concept, "classType": "EPC"}]
                }
            },
            {
                "drugMemberGroup": {
                    "drugMember": [{"minConcept": {"name": "vandetanib"}}]
                }
            },
        ],
        {"class_id": "N0000175605"},
    )
    assert sent[2]["relaSource"] == "FDASPL"
    assert result["data"][0]["name"] == "vandetanib"
    assert result["metadata"]["rela_source"] == "FDASPL"
    assert result["metadata"]["requested_rela_source"] == "ATC"


def test_a_failed_look_at_the_class_is_not_a_missing_class():
    answers = iter([_answer({}), _answer(status=503)])
    tool = rxclass_tool.RxClassTool(
        {"name": "x", "fields": {"operation": "get_class_members"}}
    )
    with patch.object(
        rxclass_tool.requests, "get", side_effect=lambda *_, **__: next(answers)
    ):
        result = tool.run({"class_id": "N0000175605"})
    assert result["status"] == "error"
    assert "HTTP 503" in result["error"]
    assert result["retryable"] is True


def test_genes_may_be_given_by_identifier():
    """Entrez, Ensembl and UniProt IDs were resolved by the former search."""
    asked = {}

    def post(url, data=None, **_):
        asked.update(data)
        return _answer([{"query": "7157", "symbol": "TP53"}])

    tool = enrichr_tool.EnrichrTool({"name": "enrichr_gene_enrichment_analysis"})
    with patch.object(enrichr_tool.requests, "post", side_effect=post):
        assert tool._official_symbols(["7157"]) == {"7157": "TP53"}
    assert {"entrezgene", "ensembl.gene", "uniprot"} <= set(asked["scopes"].split(","))
