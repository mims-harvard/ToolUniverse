"""Unit tests for PMCFullTextSearchTool, clinical_query_terms, and ReferenceFindStatementsTool."""

import pytest

from tooluniverse.clinical_query_terms import clinical_terms, parse_clinical_query
from tooluniverse.ncbi_bookshelf_reference_tool import ReferenceFindStatementsTool
from tooluniverse.pmc_fulltext_search_tool import PMCFullTextSearchTool
from tooluniverse.reference_sentence_index import sentences as split_ref_sentences
from tooluniverse.reference_sentence_index import stems as ref_stems


@pytest.mark.unit
def test_clinical_query_terms_parsing_and_stemming():
    """clinical_query_terms parses topic/aspect terms cleanly even without a local drug lexicon."""
    medicines, topic, aspect = parse_clinical_query("vancomycin preterm neonate dosing interval")
    assert isinstance(medicines, list)
    assert topic or aspect
    assert "dosing" in clinical_terms("dosing interval") or "dos" in " ".join(clinical_terms("dosing interval"))


@pytest.mark.unit
def test_reference_sentence_index_helpers():
    """Sentence splitter and stemmer handle clinical reference prose cleanly."""
    sents = split_ref_sentences("Colchicine is contraindicated in severe renal impairment. Monitor CK levels.")
    assert len(sents) == 2
    st = ref_stems("renal impairment dosing")
    assert len(st) >= 3


@pytest.mark.unit
def test_pmc_fulltext_tool_validates_empty_query():
    """PMCFullTextSearchTool rejects empty queries with a clear structured error."""
    tool = PMCFullTextSearchTool({"name": "PMC_search_fulltext"})
    res = tool.run({"query": ""})
    assert isinstance(res, dict)
    assert res.get("status") == "error" or res.get("error")


@pytest.mark.unit
def test_reference_find_statements_validates_missing_inputs():
    """ReferenceFindStatementsTool validates required medicine and condition arguments."""
    tool = ReferenceFindStatementsTool({"name": "Reference_find_statements"})
    res = tool.run({"medicine": "", "condition": ""})
    assert isinstance(res, dict)
    assert res.get("status") == "error" or res.get("error")
