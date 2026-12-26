"""The keyword search returns what scoring every tool one at a time returns."""

import json
import math
import random
from collections import Counter
from unittest.mock import MagicMock

import pytest

from tooluniverse.tool_finder_keyword import ToolFinderKeyword

pytestmark = pytest.mark.unit

WORDS = "gene protein drug search get the of α-synuclein TP53 structure id il-6".split()


def _catalogue(rng, size=60):
    def some(most):
        return rng.choices(WORDS, k=rng.randint(1, most))

    tools = [
        {
            "name": f"{'_'.join(some(3))}_{number}",
            "description": " ".join(some(12)),
            "type": rng.choice(["GeneTool", "DrugTool", ""]),
            "category": rng.choice(["protein structure", "drug"]),
            "parameter": {"properties": {rng.choice(WORDS): {}}},
        }
        for number in range(size)
    ]
    # A name inside a longer query, a space in a name, no description, no category.
    return tools + [
        {"name": "Gene", "description": "GENE\nsearch"},
        {"name": "drug search", "description": "", "category": "drug"},
    ]


def _finder(tools, **config):
    tooluniverse = MagicMock()
    tooluniverse.all_tool_dict = {tool["name"]: tool for tool in tools}
    tooluniverse.return_all_loaded_tools.side_effect = lambda **_: list(tools)
    tooluniverse._excluded_api_key_tool_configs = {}
    tooluniverse._excluded_api_key_tools = {}
    return ToolFinderKeyword(config, tooluniverse=tooluniverse)


def _plain(finder, tools, query):
    """(score, name) of every match, best first, straight from the two formulas."""
    query = query.replace("_", " ")
    asked = Counter(finder._extract_phrases(finder._tokenize_and_normalize(query)))
    if not asked:  # nothing but stop words
        return []
    documents = []
    for tool in tools:
        fields = [
            tool.get(k) or "" for k in ("name", "description", "type", "category")
        ]
        fields += tool.get("parameter", {}).get("properties", {})
        words = finder._tokenize_and_normalize(" ".join(fields))
        documents.append((len(words), Counter(finder._extract_phrases(words))))
    average = sum(length for length, _ in documents) / len(documents)
    found = []
    holders = {term: sum(term in counts for _, counts in documents) for term in asked}
    for tool, (length, counts) in zip(tools, documents):
        score = 0.0
        for term, times in asked.items():
            if counts[term]:
                idf = math.log((len(documents) + 1) / (holders[term] + 0.5))
                weight = idf * math.log(1 + times) * 0.3 ** term.count(" ")
                norm = 1.5 * (0.25 + 0.75 * max(length, 1) / average)
                score += weight * counts[term] * 2.5 / (counts[term] + norm)
        score += finder._calculate_exact_match_bonus(query, tool)
        if score > 0:
            found.append((score, tool["name"]))
    return sorted(found, key=lambda hit: -round(hit[0], 4))


def _check(finder, tools, query, limit, offset=0):
    got = json.loads(
        finder._run_json_search(
            {"description": query, "limit": limit, "offset": offset}
        )
    )
    expected = _plain(finder, tools, query)
    assert got["total_matches"] == len(expected), query
    page = expected[offset : offset + limit]
    assert [tool["name"] for tool in got["tools"]] == [name for _, name in page], query
    assert [tool["relevance_score"] for tool in got["tools"]] == pytest.approx(
        [score for score, _ in page], abs=1e-4
    )


def test_same_tools_order_and_scores_as_scoring_each_tool():
    rng = random.Random(3)
    tools = _catalogue(rng)
    finder = _finder(tools)
    queries = [" ".join(rng.choices(WORDS, k=rng.randint(1, 5))) for _ in range(80)]
    queries += [tool["name"] for tool in tools[::20]] + ["drug search", "gene\nsearch"]
    queries += [
        "ene",
        "find the drug_search for me",
        "protein str",
        "蛋白质 gene",
        "\0 id",
    ]
    for query in queries:
        _check(finder, tools, query, rng.choice([1, 5, 20, 100]), rng.choice([0, 0, 7]))


def test_added_and_removed_tools_are_seen_by_the_next_search():
    tools = _catalogue(random.Random(4))
    finder = _finder(tools)
    _check(finder, tools, "gene search", 20)
    del tools[10:60]
    tools.insert(0, {"name": "gene_search", "description": "gene search"})
    _check(finder, tools, "gene search", 20)
    _check(finder, tools, "gene_search", 20)


def test_category_settings_only_hide_tools():
    tools = _catalogue(random.Random(5))
    arguments = {"description": "drug gene", "limit": 500}
    every = json.loads(_finder(tools)._run_json_search(arguments))["tools"]
    for config, kept in (
        ({"include_categories": ["drug"]}, lambda category: category == "drug"),
        ({"exclude_categories": ["drug"]}, lambda category: category != "drug"),
    ):
        found = json.loads(_finder(tools, **config)._run_json_search(arguments))
        assert found["tools"] == [tool for tool in every if kept(tool["category"])]
