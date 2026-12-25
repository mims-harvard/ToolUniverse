"""Which tools hold a term and how often, for the keyword finder.

The catalogue has about 200,000 distinct words and phrases. As dicts, lists and
strings they took close to 80 MB; the arrays here take about 5. A term is kept as
its 64-bit hash, so its text is not stored.
"""

from array import array
from bisect import bisect_left
from itertools import compress, islice
from operator import ne
from typing import List, Mapping, Tuple


class TermPostings:
    """``add`` every document, ``freeze``, then ``get``."""

    def __init__(self) -> None:
        self._names: List[str] = []
        self._hashes = array("q")
        self._documents = array("I")
        self._counts = array("I")
        # After freeze: distinct hashes in order, and where the entries of each start.
        self._terms = array("q")
        self._starts = array("I", [0])

    def add(self, name: str, term_counts: Mapping[str, int]) -> None:
        number = len(self._names)
        self._names.append(name)
        self._hashes.extend(map(hash, term_counts))
        self._counts.extend(term_counts.values())
        self._documents.extend([number] * len(term_counts))

    def freeze(self) -> "TermPostings":
        # A stable sort, so the documents of a term stay in the order added.
        hashes = self._hashes
        order = sorted(range(len(hashes)), key=hashes.__getitem__)
        self._documents = array("I", map(self._documents.__getitem__, order))
        self._counts = array("I", map(self._counts.__getitem__, order))
        hashes = array("q", map(hashes.__getitem__, order))
        starts = array("I", [0])
        # Where the hash differs from the one before it.
        starts.extend(
            compress(range(1, len(hashes)), map(ne, hashes, islice(hashes, 1, None)))
        )
        self._terms = array("q", map(hashes.__getitem__, starts)) if hashes else hashes
        if hashes:
            starts.append(len(hashes))
        self._starts = starts
        self._hashes = array("q")
        return self

    def get(self, term: str) -> List[Tuple[str, int]]:
        """(document name, count) for each document holding the term."""
        wanted = hash(term)
        at = bisect_left(self._terms, wanted)
        if at == len(self._terms) or self._terms[at] != wanted:
            return []
        entries = slice(self._starts[at], self._starts[at + 1])
        names = self._names
        return [
            (names[number], count)
            for number, count in zip(self._documents[entries], self._counts[entries])
        ]
