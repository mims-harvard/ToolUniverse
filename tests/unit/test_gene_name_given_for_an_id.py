"""A gene's name is given as the reason when it is why nothing was found.

InterPro answered "0 domains" for EGFR, PDBe "HTTP error: 422", OMA "HTTP error:
404": nothing told the caller that the accession, P00533, was needed. "HER2" had
"0 mutations", because the database files the gene under ERBB2.
"""

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import ToolUniverse
from tooluniverse import identifier_advice
from tooluniverse.identifier_advice import with_identifier_advice

pytestmark = pytest.mark.unit

UNIPROT = {
    "parameter": {"properties": {"accession": {"description": "UniProt accession"}}}
}
ENSEMBL = {"parameter": {"properties": {"gene_id": {"description": "Ensembl gene ID"}}}}
EITHER = {
    "parameter": {
        "properties": {"uniprot_id": {"description": "UniProt ID or gene symbol"}}
    }
}
EMPTY = {"status": "success", "data": []}
GENE = {
    "symbol": "EGFR",
    "uniprot": {"Swiss-Prot": "P00533"},
    "ensembl": [{"gene": "ENSG00000146648"}],
}


@pytest.fixture(autouse=True)
def forget_genes(monkeypatch):
    identifier_advice._human_genes.cache_clear()
    monkeypatch.setattr(identifier_advice, "_no_lookup_before", 0.0)


@pytest.fixture
def mygene():
    with patch("tooluniverse.identifier_advice.requests.get") as get:
        get.return_value = MagicMock(json=lambda: {"hits": [GENE]})
        yield get


@pytest.mark.parametrize(
    "config,arguments,identifier",
    [
        (UNIPROT, {"accession": "EGFR"}, "P00533"),
        (ENSEMBL, {"gene_id": "EGFR"}, "ENSG00000146648"),
    ],
)
def test_the_human_identifier_is_named(mygene, config, arguments, identifier):
    empty = with_identifier_advice(config, arguments, EMPTY)
    assert empty["data"] == [] and identifier in empty["metadata"]["note"]
    failed = with_identifier_advice(
        config, arguments, {"status": "error", "error": "HTTP error: 422"}
    )
    assert identifier in failed["error"] and "HTTP error: 422" in failed["error"]


def test_an_answer_that_only_repeats_the_question_is_empty(mygene):
    result = {
        "status": "success",
        "data": {"uniprots": ["EGFR"], "affinities": []},
        "metadata": {"note": "No records."},
    }
    note = with_identifier_advice(UNIPROT, {"accession": "EGFR"}, result)["metadata"]
    assert "P00533" in note["note"] and "No records." in note["note"]


@pytest.mark.parametrize(
    "config,arguments,result",
    [
        (UNIPROT, {"accession": "P00533"}, EMPTY),
        (UNIPROT, {"accession": "p00533-2"}, EMPTY),
        (UNIPROT, {"accession": "EGFR_HUMAN"}, EMPTY),
        (ENSEMBL, {"gene_id": "ENSMUSG00000020122"}, EMPTY),
        (EITHER, {"uniprot_id": "EGFR"}, EMPTY),
        (UNIPROT, {"accession": "EGFR"}, {"status": "success", "data": [1]}),
    ],
)
def test_nothing_is_added_or_asked_otherwise(mygene, config, arguments, result):
    assert with_identifier_advice(config, arguments, result) is result
    mygene.assert_not_called()


def test_the_advice_stands_without_the_lookup():
    import requests

    with patch(
        "tooluniverse.identifier_advice.requests.get", side_effect=requests.Timeout
    ):
        result = with_identifier_advice(UNIPROT, {"accession": "EGFR"}, EMPTY)
    assert result["metadata"]["note"] == (
        "'EGFR' is not a UniProt accession, which accession needs."
    )


@pytest.mark.parametrize("run", ["run_one_function", "run_one_function_async"])
def test_both_ways_of_running_a_tool_give_it(mygene, run):
    tu = ToolUniverse()
    tu.load_tools(include_tools=["InterPro_get_protein_domains"])
    call = {"name": "InterPro_get_protein_domains", "arguments": {"protein_id": "EGFR"}}
    empty = MagicMock(status_code=204, content=b"")
    with patch("requests.Session.get", return_value=empty):
        result = getattr(tu, run)(call, use_cache=False)
        if run.endswith("async"):
            result = asyncio.run(result)
    assert "P00533" in result["metadata"]["note"]


SYMBOL = {"parameter": {"properties": {"gene_symbol": {"description": "Gene symbol"}}}}
NO_MUTATIONS = {
    "status": "success",
    "data": {"gene_info": {}, "genes": {"nodes": []}, "total": 0},
}


@pytest.mark.parametrize("given", [{"gene_symbol": "HER1"}, {"genes": ["HER1"]}])
def test_the_official_symbol_is_named_for_another_name(mygene, given):
    result = with_identifier_advice(SYMBOL, given, NO_MUTATIONS)
    assert "try EGFR" in result["metadata"]["note"]


@pytest.mark.parametrize(
    "arguments",
    [
        {"gene_symbol": "EGFR"},
        {"gene_symbol": "egfr"},
        {"gene_symbol": "HER1", "species": "mouse"},
        {"genes": ["HER1", "KRAS"]},
        {"keyword": "HER1"},
    ],
)
def test_no_advice_for_an_official_symbol_or_another_species(mygene, arguments):
    assert with_identifier_advice(SYMBOL, arguments, NO_MUTATIONS) is NO_MUTATIONS


@pytest.mark.parametrize(
    "data",
    [
        {"total": 12, "filters": {}},
        {"score": 0.7, "warnings": []},
        {"summary": "Receptor tyrosine kinase", "synonyms": []},
    ],
)
def test_an_answer_with_a_finding_is_not_empty(mygene, data):
    result = {"status": "success", "data": data}
    assert with_identifier_advice(SYMBOL, {"gene_symbol": "HER1"}, result) is result
    mygene.assert_not_called()


def test_values_about_the_call_are_not_findings(mygene):
    data = {"gene": "HER1", "page": 1, "page_size": 50, "total": 0, "variants": []}
    result = {"status": "success", "data": data}
    answer = with_identifier_advice(SYMBOL, {"gene_symbol": "HER1"}, result)
    assert "try EGFR" in answer["metadata"]["note"]


@pytest.mark.parametrize(
    "error",
    [
        {"error": "DISGENET_API_KEY is required"},
        {"error": "Request timed out after 30 seconds"},
        {"error": "HTTP error: 429"},
        {"error": "503 Server Error: Backend is unhealthy"},
        {"error": "Service failed", "status_code": 502},
        {"error": "HTTPSConnectionPool: Max retries exceeded"},
    ],
)
def test_the_name_is_not_blamed_for_an_unrelated_failure(mygene, error):
    result = {"status": "error", **error}
    assert with_identifier_advice(SYMBOL, {"gene_symbol": "HER1"}, result) is result
    mygene.assert_not_called()


def test_mygene_is_not_asked_again_while_it_is_down():
    import requests

    with patch(
        "tooluniverse.identifier_advice.requests.get", side_effect=requests.Timeout
    ) as get:
        for name in ("HER1", "HER2", "HER3"):
            with_identifier_advice(SYMBOL, {"gene_symbol": name}, NO_MUTATIONS)
    assert get.call_count == 1


def _named(*symbols):
    return MagicMock(json=lambda: {"hits": [{"symbol": s} for s in symbols]})


def test_an_official_symbol_is_not_taken_for_the_alias_of_another_gene(mygene):
    """MyGene lists FASN, an alias of which is FAS, before FAS itself."""
    mygene.return_value = _named("FASN", "FAS")
    given = {"gene_symbol": "FAS"}
    assert with_identifier_advice(SYMBOL, given, NO_MUTATIONS) is NO_MUTATIONS


@pytest.mark.parametrize(
    "config,parameter", [(SYMBOL, "gene_symbol"), (UNIPROT, "accession")]
)
def test_every_gene_with_that_alias_is_named(mygene, config, parameter):
    """CD20 is an alias of KRT20 too, which MyGene lists first."""
    mygene.return_value = _named("KRT20", "MS4A1")
    result = with_identifier_advice(config, {parameter: "CD20"}, NO_MUTATIONS)
    assert "KRT20, MS4A1" in result["metadata"]["note"]


def test_no_human_identifier_for_another_species(mygene):
    given = {"accession": "EGFR", "organism": "mouse"}
    note = with_identifier_advice(UNIPROT, given, EMPTY)["metadata"]["note"]
    assert "not a UniProt accession" in note and "P00533" not in note
    mygene.assert_not_called()


def test_a_parameter_that_only_resembles_gene_is_not_one(mygene):
    given = {"generic_name": "CAT", "gene_set_name": "HER1"}
    assert with_identifier_advice(SYMBOL, given, NO_MUTATIONS) is NO_MUTATIONS
    mygene.assert_not_called()
