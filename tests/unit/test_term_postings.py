"""The array-backed postings answer like the dict of lists they stand in for."""

import random
import re
from array import array
from collections import Counter, defaultdict

import pytest

from tooluniverse._term_postings import TermPostings
from tooluniverse.tool_finder_keyword import ToolFinderKeyword

pytestmark = pytest.mark.unit


def test_matches_a_dict_of_lists_on_random_documents():
    rng = random.Random(7)
    words = [f"w{n}" for n in range(300)] + ["two words", "é"]
    expected = defaultdict(list)
    postings = TermPostings()
    for number in range(200):
        counts = Counter(rng.choices(words, k=rng.randrange(40)))
        postings.add(f"doc{number}", counts)
        for term, count in counts.items():
            expected[term].append((f"doc{number}", count))
    postings.freeze()
    for term in words + ["absent", ""]:
        assert postings.get(term) == expected.get(term, [])


def test_an_empty_index_holds_nothing():
    assert TermPostings().get("a") == []
    assert TermPostings().freeze().get("a") == []


def test_the_storage_is_a_few_bytes_per_entry():
    postings = TermPostings()
    for number in range(100):
        postings.add(str(number), {f"term {number} {n}": 1 for n in range(100)})
    postings.freeze()
    arrays = [v for v in vars(postings).values() if hasattr(v, "itemsize")]
    assert sum(len(a) * a.itemsize for a in arrays) <= 10_000 * 20 + 4


def _plain_terms(finder, text):
    """The words and phrases of a text, one plain step after the other."""
    text = text.lower()
    words = re.findall(r"\b[a-zA-Z][a-zA-Z0-9]*\b", text)
    for found in re.findall(r"\b[a-zA-Z][a-zA-Z0-9]*(?:-[a-zA-Z0-9]+)+\b", text):
        if found.replace("-", "") not in words:
            words.append(found.replace("-", ""))
    words = [finder._apply_stemming(w) for w in words if w not in finder.STOP_WORDS]
    words = [w for w in words if len(w) >= 2]
    return words, words + [
        " ".join(words[i : i + length])
        for length in (2, 3)
        for i in range(len(words) - length + 1)
    ]


def test_the_index_equals_a_plain_build_in_content_and_order():
    rng = random.Random(11)
    words = (
        "protein proteins the of IL-6 il6 KRAS-G12C gene_id 5-HT α-synuclein naïve "
        "\u212aelvin \u0130x x a-b-c COVID-19 searches analyses 3D -- (drug), drug. a1_b"
    ).split() + [f"word{n}" for n in range(400)]
    tools = [
        {
            "name": f"Tool-{n} {rng.choice(words)}_{n}",
            "description": " ".join(rng.choices(words, k=rng.randrange(60))),
            "type": rng.choice(words),
            "category": rng.choice(words),
            "parameter": {"properties": dict.fromkeys(rng.sample(words, 3))},
        }
        for n in range(150)
    ]
    finder = ToolFinderKeyword({})
    finder._build_tool_index(tools)

    entries = []
    for number, tool in enumerate(tools):
        fields = [tool[key] for key in ("name", "description", "type", "category")]
        single, terms = _plain_terms(
            finder, " ".join(fields + list(tool["parameter"]["properties"]))
        )
        indexed = finder._tool_index[tool["name"]]
        assert indexed["raw_token_count"] == len(single)
        assert indexed["total_terms"] == len(terms)
        entries += [(hash(t), number, count) for t, count in Counter(terms).items()]
    entries.sort(key=lambda entry: entry[0])
    hashes = [entry[0] for entry in entries]
    first = [i for i, h in enumerate(hashes) if i == 0 or h != hashes[i - 1]]

    postings = finder._postings
    assert postings._names == [tool["name"] for tool in tools]
    assert postings._terms == array("q", [hashes[i] for i in first])
    assert postings._starts == array("I", [*first, len(hashes)])
    assert postings._documents == array("I", [entry[1] for entry in entries])
    assert postings._counts == array("I", [entry[2] for entry in entries])
