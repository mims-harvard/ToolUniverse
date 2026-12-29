"""PMC_search_fulltext's review/guideline fallback must actually restrict.

NCBI's ``pmc`` database has no publication-type field, so esearch silently
rewrites ``review[pt]`` to ``"review"[All Fields]``. Measured live on
2026-12-29 (db=pmc, retmax=0):

    (review[pt] OR guideline[pt] OR "practice guideline"[pt]
     OR "systematic review"[pt])                               8,225,917
    (review[ti] OR guideline[ti] OR "practice guideline"[ti]
     OR "systematic review"[ti] OR meta-analysis[ti]
     OR consensus[ti])                                           520,762

    vancomycin[tiab] AND neonate[tiab]                                66
      ... AND <the [pt] clause>                                       52
      ... AND <the [ti] clause>                                        5

The [pt] form kept every article that merely says "review" somewhere in its
full text, i.e. it narrowed nothing.
"""

from tooluniverse import pmc_fulltext_search_tool as mod


def test_the_review_fallback_uses_a_field_db_pmc_indexes():
    clause = mod.FILTER_REVIEW
    assert "[pt]" not in clause.lower(), (
        "db=pmc has no publication-type field; esearch degrades [pt] to "
        "[All Fields] without reporting it"
    )
    assert "[ti]" in clause.lower()
    for word in ("review", "guideline", "meta-analysis"):
        assert word in clause.lower()


def test_the_review_fallback_reaches_the_search_plan():
    tool = mod.PMCFullTextSearchTool({"name": "PMC_search_fulltext"})
    plan = tool._search_plan(
        [("vancomycin", "vancomycin")], ["neonate", "dosing"], ["dosing"]
    )
    flat = [clause for clauses in plan for clause in clauses]
    assert mod.FILTER_REVIEW in flat
