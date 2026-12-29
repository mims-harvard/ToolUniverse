"""A gene symbol or organism in the wrong case was answered "no such gene".

The NCBI Pathogen Detection backend matches `element_symbol`, `taxgroup_name`,
`allele` and `gene_family` case-sensitively and answers a mis-cased value with
an ordinary empty result set. Measured live 2026-12-29:

    element_symbol==["blandm-1"]                     ->         0
    element_symbol_nocase==["blandm-1"]              ->    42,400
    element_symbol==["blaNDM-1"]                     ->    42,400
    taxgroup_name==["klebsiella pneumoniae"]         ->         0
    taxgroup_name_nocase==["klebsiella pneumoniae"]  -> 6,949,087
    taxgroup_name==["Klebsiella pneumoniae"]         -> 6,949,087

So every filter field has a `_nocase` twin that returns the same records, and
the wrapper now queries that one with a lower-cased token: "blandm-1",
"BLANDM-1" and "blaNDM-1" all answer 42,400 instead of one of them answering 0.
"""

import pytest

from tooluniverse.ncbi_pathogen_amr_tool import NCBIPathogenAMRTool


class _Response:
    status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return {
            "success": True,
            "ngout": {"data": {"content": [], "totalCount": 42400}},
        }


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def fake_post(url, data=None, headers=None, timeout=None):
        calls.append(data)
        return _Response()

    monkeypatch.setattr(
        "tooluniverse.ncbi_pathogen_amr_tool.requests.post", fake_post
    )
    return calls


def _tool(operation):
    return NCBIPathogenAMRTool(
        {
            "name": "NCBI_test",
            "type": "NCBIPathogenAMRTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )


def test_a_mis_cased_gene_symbol_is_sent_to_the_case_insensitive_field(sent):
    _tool("search_amr_elements").run(
        {"operation": "search_amr_elements", "element_symbol": "blandm-1"}
    )
    assert 'element_symbol_nocase==["blandm-1"]' in sent[0]["q"]


def test_the_symbol_is_lower_cased_whatever_the_caller_typed(sent):
    for typed in ("blaNDM-1", "BLANDM-1", "BlaNdm-1"):
        sent.clear()
        _tool("search_amr_elements").run(
            {"operation": "search_amr_elements", "element_symbol": typed}
        )
        assert 'element_symbol_nocase==["blandm-1"]' in sent[0]["q"], typed


def test_organism_is_matched_case_insensitively(sent):
    _tool("search_amr_elements").run(
        {
            "operation": "search_amr_elements",
            "organism": "Klebsiella Pneumoniae",
        }
    )
    assert 'taxgroup_name_nocase==["klebsiella pneumoniae"]' in sent[0]["q"]


def test_reference_catalogue_allele_and_family_are_case_insensitive(sent):
    _tool("reference_gene_lookup").run(
        {
            "operation": "reference_gene_lookup",
            "allele": "BLANDM-1",
            "gene_family": "blaNDM",
        }
    )
    query = sent[0]["q"]
    assert 'allele_nocase==["blandm-1"]' in query
    assert 'gene_family_nocase==["blandm"]' in query


def test_element_type_and_drug_class_keep_their_upper_case_form(sent):
    _tool("search_amr_elements").run(
        {
            "operation": "search_amr_elements",
            "element_type": "amr",
            "drug_class": "beta-lactam",
        }
    )
    query = sent[0]["q"]
    assert 'type==["AMR"]' in query
    assert 'class==["BETA-LACTAM"]' in query
