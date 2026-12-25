"""The array-backed postings answer like the dict of lists they stand in for."""

import random
from collections import Counter, defaultdict

import pytest

from tooluniverse._term_postings import TermPostings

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
