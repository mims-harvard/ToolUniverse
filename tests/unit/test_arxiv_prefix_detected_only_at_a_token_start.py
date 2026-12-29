"""An arXiv field prefix is only a prefix where arXiv would read one.

ArXivTool passes a query straight through when it looks like it already uses
arXiv's field syntax, and otherwise joins the tokens with ``all:`` ... ``AND``.
The test for field syntax searched for "au:", "ti:", "abs:", "cat:", "co:",
"jr:", "rn:", "id:" and "all:" *anywhere* in the string, so any ordinary word
ending in one of those letter pairs and followed by a colon -- "COVID:",
"amyloid:", "in vitro:" -- was mistaken for a prefix and the query went to
arXiv untouched. arXiv does not reject an unknown prefix; it answers something
else. Measured live on export.arxiv.org on 2026-12-29 (totalResults):

    COVID: vaccine efficacy                            32,631
    all:COVID AND all:vaccine AND all:efficacy            109
    amyloid: a review of aggregation                1,182,346

Through the tool, "COVID: vaccine efficacy" now reports 109 matches and leads
with vaccine papers.
"""

import pytest

from tooluniverse.arxiv_tool import ArXivTool

pytestmark = pytest.mark.unit


def _build(query):
    return ArXivTool({"name": "ArXiv_search_papers", "fields": {}})._build_search_query(
        query
    )


@pytest.mark.parametrize(
    "query, expected",
    [
        ("COVID: vaccine efficacy", "all:COVID: AND all:vaccine AND all:efficacy"),
        ("plasmid: cloning", "all:plasmid: AND all:cloning"),
    ],
)
def test_a_colon_inside_a_word_is_not_a_field_prefix(query, expected):
    assert _build(query) == expected


@pytest.mark.parametrize(
    "query, expected",
    [
        ("au:Shanghua Gao", 'au:"Shanghua Gao"'),
        ('ti:"protein folding"', 'ti:"protein folding"'),
        ("au:Hinton AND cat:cs.LG", "au:Hinton AND cat:cs.LG"),
        ("all:transformer", "all:transformer"),
        ("cat:cs.LG OR cat:stat.ML", "cat:cs.LG OR cat:stat.ML"),
    ],
)
def test_a_real_field_prefix_is_still_passed_through(query, expected):
    assert _build(query) == expected


def test_plain_keywords_are_still_anded():
    assert _build("protein language model") == (
        "all:protein AND all:language AND all:model"
    )
    assert _build('"protein folding" prediction') == (
        'all:"protein folding" AND all:prediction'
    )
