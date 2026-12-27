"""Singular and plural must match, and searches in several threads must not mix."""

import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest

from tooluniverse.tool_finder_jev import ToolFinderJev
from tooluniverse.tool_finder_keyword import ToolFinderKeyword

pytestmark = pytest.mark.unit


def _finder(tools):
    tooluniverse = MagicMock()
    tooluniverse.all_tool_dict = {tool["name"]: tool for tool in tools}
    tooluniverse.return_all_loaded_tools.side_effect = lambda **_: list(tools)
    tooluniverse._excluded_api_key_tool_configs = {}
    tooluniverse.get_tool_specification_by_names.return_value = []
    return ToolFinderKeyword({"name": "Tool_Finder_Keyword"}, tooluniverse=tooluniverse)


def _tool(name, description, category):
    return {
        "name": name,
        "description": description,
        "type": "T",
        "category": category,
        "parameter": {},
    }


@pytest.mark.parametrize(
    "one, many",
    [
        ("interaction", "interactions"),
        ("mutation", "mutations"),
        ("study", "studies"),
        ("gene", "genes"),
        ("disease", "diseases"),
        ("pathway", "pathways"),
        ("virus", "viruses"),
        ("analysis", "analyses"),
        ("diagnosis", "diagnoses"),
        ("api", "apis"),
        ("doi", "dois"),
        ("cache", "caches"),
        ("search", "searches"),
    ],
)
def test_singular_and_plural_become_the_same_word(one, many):
    finder = _finder([])
    assert finder._tokenize_and_normalize(one) == finder._tokenize_and_normalize(many)


def test_words_that_only_look_plural_are_kept():
    assert _finder([])._tokenize_and_normalize("virus analysis") == [
        "virus",
        "analysis",
    ]


def test_searches_in_several_threads_match_searches_one_at_a_time():
    tools = [
        _tool(f"{topic}_tool_{i}", f"Look up {topic} records {i}", topic)
        for topic in ("protein", "variant", "drug", "trial")
        for i in range(60)
    ]
    jobs = [(topic, [topic]) for topic in ("protein", "variant", "drug", "trial")] * 15

    def names(finder, job):
        query, categories = job
        found = json.loads(
            finder._run_json_search(
                {"query": query, "categories": categories, "limit": 100}
            )
        )
        return [tool["name"] for tool in found["tools"]]

    expected = [names(_finder(tools), job) for job in jobs[:4]] * 15
    shared = _finder(tools)
    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(lambda job: names(shared, job), jobs)) == expected


def test_jev_searches_in_several_threads_use_their_own_index(monkeypatch):
    topics = ("protein", "variant", "drug", "trial")
    tools = [
        _tool(f"{topic}_tool_{i}", f"Look up {topic} records {i}", topic)
        for topic in topics
        for i in range(60)
    ]
    tooluniverse = MagicMock()
    tooluniverse.return_all_loaded_tools.side_effect = lambda **_: list(tools)
    finder = ToolFinderJev({"name": "Tool_Finder_Jev"}, tooluniverse=tooluniverse)
    seen = []

    def grade(query, candidates, _descriptions):
        seen.append((query, {name.split("_")[0] for name in candidates}))
        return [1.0] * len(candidates)

    monkeypatch.setattr(finder, "_grade", grade)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda topic: finder._search(topic, 5, [topic]), topics * 15))
    assert len(seen) == 60
    assert all(found == {topic} for topic, found in seen)
