"""A category filter that matches nothing must say the category is unknown.

``grep_tools(pattern="gene", categories=["UniProt"])`` answered
``{"total_matches": 0, "status": "success"}`` and nothing else. The real
category is ``uniprot``; the names are case-sensitive and
``list_tools(mode="categories")`` is the only place they are written down, so
a caller read the zero as "ToolUniverse has no such tool".

On origin/main both ``test_*_names_an_unknown_category`` fail: the answer has
no ``categories_not_found`` key at all.
"""

import pytest

import tooluniverse


@pytest.fixture(scope="module")
def universe():
    universe = tooluniverse.ToolUniverse()
    universe.load_tools()
    return universe


def test_grep_tools_names_an_unknown_category(universe):
    result = universe.run(
        {
            "name": "grep_tools",
            "arguments": {"pattern": "gene", "categories": ["no_such_category"]},
        }
    )
    assert result.get("total_matches") == 0
    note = result.get("categories_not_found")
    assert note, result
    assert "no_such_category" in note


def test_list_tools_names_an_unknown_category(universe):
    result = universe.run(
        {
            "name": "list_tools",
            "arguments": {"mode": "names", "categories": ["no_such_category"]},
        }
    )
    note = result.get("categories_not_found")
    assert note, result
    assert "no_such_category" in note


def test_a_case_mismatch_is_named_with_the_right_spelling(universe):
    """`uniprot` exists; `UniProt` does not, and nothing said which."""
    assert "uniprot" in universe.tool_category_dicts
    result = universe.run(
        {
            "name": "grep_tools",
            "arguments": {"pattern": "gene", "categories": ["UniProt"]},
        }
    )
    note = result.get("categories_not_found") or ""
    assert "'UniProt' -> 'uniprot'" in note, note


def test_a_real_category_is_left_alone(universe):
    result = universe.run(
        {
            "name": "grep_tools",
            "arguments": {"pattern": "uniprot", "categories": ["uniprot"]},
        }
    )
    assert result.get("categories_not_found") is None, result
    assert result.get("total_matches", 0) > 0, result
