"""The query converter emitted queries that match nothing and called them valid.

``cellosaurus_query_converter`` turns a natural-language request into a Solr
query for ``cellosaurus_search_cell_lines``. Measured on 2026-12-29 by running
each generated query through that search tool, **1 of 9** natural-language
inputs produced a query that matched any cell line on origin/main -- and the
one that did was the single word "HeLa". Both of the converter's own
``test_examples`` returned zero, and every answer carried
``is_valid: true, validation_message: "Valid Solr query"``.

    "human cancer cells"
      -> (ox:9606 AND char:cancer AND cell:cells
          AND char:human cancer AND char:cancer cells)      total 0
    "HeLa cells AND lung"
      -> (cell:cells AND anec:and AND site:lung
          AND cell:hela cells AND cell:cells and
          AND site:and lung)                                total 0

Five separate faults, each verified against the live service:

1. Solr's boolean operators were mapped to fields as values: "and" became
   ``anec:and`` by string similarity, and then seeded the phrases "cells and"
   and "and lung".
2. The registry's own generic nouns became values: ``cell:cells`` matches 0 of
   169,026 cell lines, so it zeroed every query containing the word "cells".
3. A value identical to its field's own name is a no-op: ``ko:knockout``,
   ``from:from``, ``char:characteristics``.
4. A term's spelling similarity to a field's *name* was treated as evidence
   that the term belongs in that field: "crispr" scored 0.44 against
   "registration" and became ``reg:crispr``, "tissue" 0.47 against
   "misspelling".
5. A term that mapped to no field was dropped from the query altogether, so
   the answer was about something else: "HeLa cells AND lung" became
   ``site:lung`` -- 4,323 lung lines, HeLa nowhere in the criteria. Keeping it
   as a free-text conjunct gives ``site:lung AND hela`` -> 9 HeLa-derived lung
   lines.

After the repair the same nine inputs give 7 non-zero. The two that still match
nothing do so because of which field a domain word maps to (``char:cancer``
covers 44 cell lines where ``ca:"Cancer cell line"`` covers 43,543), which this
change does not touch.

Every test below fails on current origin/main. No network: each asserts on the
query string the converter builds.
"""

import pytest

from tooluniverse.cellosaurus_tool import CellosaurusQueryConverterTool

pytestmark = pytest.mark.unit


def _converter():
    return CellosaurusQueryConverterTool(
        {
            "name": "cellosaurus_query_converter",
            "type": "CellosaurusQueryConverterTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _query(text):
    result = _converter().run({"query": text, "include_explanation": False})
    assert result["success"] is True
    return result["solr_query"]


def test_a_boolean_operator_never_becomes_a_field_value():
    query = _query("HeLa cells AND lung")
    assert "anec:and" not in query
    assert ":and" not in query


def test_the_registrys_own_generic_nouns_never_become_a_field_value():
    for text in ("human cancer cells", "rat kidney cell line"):
        query = _query(text)
        assert "cell:cells" not in query
        assert "cell:cell" not in query


def test_a_value_identical_to_its_own_field_is_dropped():
    assert "ko:knockout" not in _query("CRISPR knockout HEK293")
    assert "from:from" not in _query("cell lines from breast tissue")


def test_spelling_like_a_field_name_is_not_a_field_mapping():
    """`crispr` is not a registration, however much it looks like one."""
    query = _query("CRISPR knockout HEK293")
    assert "reg:crispr" not in query
    assert "crispr" in query  # kept, as free text


def test_a_term_that_maps_to_no_field_is_kept_not_dropped():
    query = _query("HeLa cells AND lung")
    conjuncts = [part.strip(" ()") for part in query.split(" AND ")]
    assert "site:lung" in conjuncts
    # As its own free-text conjunct, not buried inside `cell:hela cells`.
    assert "hela" in conjuncts, f"HeLa was dropped from the query: {query}"


def test_a_phrase_is_not_anded_with_the_words_it_is_made_of():
    query = _query("human cancer cells")
    # "human cancer" and "cancer cells" are readings of the same text as
    # "human" and "cancer"; ANDing them can only match less than either.
    assert "human cancer" not in query
    assert "cancer cells" not in query


def test_a_multi_word_value_is_quoted():
    converter = _converter()
    built = converter._construct_solr_query(
        [("site", "mammary gland", 1.0, "keyword_match:mammary gland")],
        "mammary gland",
    )
    assert 'site:"mammary gland"' in built


def test_the_answer_no_longer_claims_the_query_is_a_working_one():
    result = _converter().run(
        {"query": "human cancer cells", "include_explanation": False}
    )
    assert result["validation_message"] != "Valid Solr query"
    assert "not tested" in result["validation_message"]
