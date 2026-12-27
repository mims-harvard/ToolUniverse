"""Orphanet: a gene symbol is matched exactly, and a failed request is not "none".

Orphadata's /genes/names/{term} matches every gene whose NAME contains the term,
and "CDK5 regulatory subunit associated protein 2" is CDK5RAP2, so CDK5 was
answered with the microcephaly of CDK5RAP2. /genes/symbols/{SYMBOL} is exact and
answers 404 for CDK5 (checked live 2026-12-25).
"""

from unittest.mock import patch

import pytest
import requests

from tooluniverse.orphanet_tool import OrphanetTool

pytestmark = pytest.mark.unit


class _Response:
    def __init__(self, status, payload=None):
        self.status_code, self.payload = status, payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)

    def json(self):
        if self.payload is None:
            raise ValueError("not JSON")
        return self.payload


def _diseases(code, term, symbol):
    return _Response(
        200,
        {
            "data": {
                "results": [
                    {
                        "ORPHAcode": code,
                        "Preferred term": term,
                        "DisorderGeneAssociation": [{"Gene": {"Symbol": symbol}}],
                    }
                ]
            }
        },
    )


GENES = {
    "/genes/symbols/FBN1": _diseases(284963, "Marfan syndrome type 1", "FBN1"),
    "/genes/names/CDK5": _diseases(2512, "Primary microcephaly", "CDK5RAP2"),
    "/genes/names/fibrillin": _diseases(284963, "Marfan syndrome type 1", "FBN1"),
    "/genes?page=1": _Response(
        200, {"data": {"results": [{"symbol": "FBN1", "name": "fibrillin 1"}]}}
    ),
}

DISEASE = {
    "/558/Name": _Response(200, {"Preferred term": "Marfan syndrome"}),
    "/558/Definition": _Response(200, {"Definition": "A connective tissue disease"}),
    "/558/Synonym": _Response(200, {"Synonym": ["MFS"]}),
    "/558/Classification": _Response(200, [{"Classification": "rare"}]),
    "/558/PreferentialParent": _Response(200, {"ORPHAcode": 1}),
    "/558/PreferentialChildren": _Response(200, [{"ORPHAcode": 284963}]),
    "/558/ICD10": _Response(200, {"References": [{"Code ICD10": "Q87.4"}]}),
    "/558/ICD11": _Response(200, {"References": [{"Code ICD11": "LD28.01"}]}),
    "/558/OMIM": _Response(200, {"References": [{"Code OMIM": "154700"}]}),
    "/rd-associated-genes/orphacodes": _Response(
        200,
        {
            "data": {
                "results": [
                    {"ORPHAcode": 284963, "Preferred term": "Marfan syndrome type 1"},
                    {"ORPHAcode": 284973, "Preferred term": "Marfan syndrome type 2"},
                ]
            }
        },
    ),
    "/orphacodes/284963": _Response(
        200,
        {
            "data": {
                "results": {"DisorderGeneAssociation": [{"Gene": {"Symbol": "FBN1"}}]}
            }
        },
    ),
    "/orphacodes/284973": _Response(
        200,
        {
            "data": {
                "results": {"DisorderGeneAssociation": [{"Gene": {"Symbol": "TGFBR2"}}]}
            }
        },
    ),
}


def _run(arguments, answers, failing=()):
    """Run the tool; an address not in `answers` is a 404, `failing` is a 500."""

    def get(url, **kwargs):
        if any(url.endswith(end) for end in failing):
            return _Response(500)
        for end, response in answers.items():
            if url.endswith(end):
                return response
        return _Response(404, "Query not found")

    with patch("tooluniverse.orphanet_tool.requests.get", side_effect=get):
        return OrphanetTool({"name": "t"}).run(arguments)


@pytest.mark.parametrize("key", ["gene_name", "gene_symbol"])
def test_a_symbol_is_not_answered_with_another_genes_disease(key):
    out = _run({"operation": "get_gene_diseases", key: "CDK5"}, GENES)
    assert out["status"] == "success"
    assert out["data"]["diseases"] == []


@pytest.mark.parametrize("written", ["FBN1", "fbn1", " FBN1 "])
def test_a_symbol_is_found_whatever_its_case(written):
    out = _run({"operation": "get_gene_diseases", "gene_symbol": written}, GENES)
    assert out["data"]["diseases"][0]["orpha_code"] == 284963
    assert out["metadata"]["matched_by"] == "gene symbol"


def test_a_word_of_a_gene_name_still_searches_names_and_says_so():
    out = _run({"operation": "get_gene_diseases", "gene_name": "fibrillin"}, GENES)
    assert out["data"]["disease_count"] == 1
    assert out["metadata"]["matched_by"] == "gene name"
    assert "not a gene symbol" in out["metadata"]["note"]


@pytest.mark.parametrize("failing", ["/genes/symbols/XYZ1", "/genes?page=1"])
def test_a_failed_gene_request_is_not_no_diseases(failing):
    out = _run(
        {"operation": "get_gene_diseases", "gene_symbol": "XYZ1"}, GENES, [failing]
    )
    assert out["status"] == "error"


def test_genes_without_the_disease_name_is_not_no_genes():
    out = _run({"operation": "get_genes", "orpha_code": "558"}, DISEASE, ["/558/Name"])
    assert out["status"] == "error"


def test_genes_name_the_subtype_that_failed():
    out = _run(
        {"operation": "get_genes", "orpha_code": "558"},
        DISEASE,
        ["/orphacodes/284973"],
    )
    assert [g["Symbol"] for g in out["data"]["genes"]] == ["FBN1"]
    assert out["metadata"]["incomplete"] is True
    assert "284973" in out["metadata"]["note"]


@pytest.mark.parametrize(
    "operation,failing,part",
    [
        ("get_disease", "/558/Definition", "Definition"),
        ("get_disease", "/558/Synonym", "Synonyms"),
        ("get_classification", "/558/PreferentialParent", "parent"),
        ("get_classification", "/558/PreferentialChildren", "children"),
        ("get_icd_mapping", "/558/OMIM", "OMIM"),
    ],
)
def test_a_failed_part_is_named(operation, failing, part):
    out = _run({"operation": operation, "orpha_code": "558"}, DISEASE, [failing])
    assert out["status"] == "success"
    assert out["metadata"]["failed_parts"] == [part]


def test_a_code_orphanet_does_not_hold_is_empty_and_a_failed_one_is_null():
    out = _run(
        {"operation": "get_icd_mapping", "orpha_code": "558"}, DISEASE, ["/558/OMIM"]
    )
    assert out["data"]["mappings"]["SNOMED-CT"] == []
    assert out["data"]["mappings"]["OMIM"] is None
    assert out["data"]["mappings"]["ICD10"] == [{"Code ICD10": "Q87.4"}]


def test_no_coding_system_answering_is_an_error():
    out = _run(
        {"operation": "get_icd_mapping", "orpha_code": "558"},
        DISEASE,
        ["/ICD10", "/ICD11", "/OMIM", "/SNOMED-CT"],
    )
    assert out["status"] == "error"


@pytest.mark.parametrize(
    "operation", ["get_disease", "get_genes", "get_classification", "get_icd_mapping"]
)
def test_a_complete_answer_is_not_marked(operation):
    out = _run({"operation": operation, "orpha_code": "558"}, DISEASE)
    assert out["status"] == "success"
    assert "incomplete" not in out["metadata"]
