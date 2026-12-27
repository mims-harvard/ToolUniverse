"""Which tools hold a term and how often, for the keyword finder.

The catalogue has about 200,000 distinct words and phrases. As dicts, lists and
strings they took close to 80 MB; the arrays here take about 5. A term is kept as
its 64-bit hash, so its text is not stored.
"""

from array import array
from bisect import bisect_left
from itertools import compress, islice
from operator import ne
from sys import byteorder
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
        # Sorted by hash, then document: one integer holds hash, document and count, so
        # the sort needs no key function. Sorting everything at once spends most of its
        # time fetching far-apart integers from main memory, so the entries go into
        # 1,024 buckets by the top bits of the hash first, each small enough to stay in
        # the processor's cache.
        little = byteorder == "little"
        pairs = array("I", bytes(8 * len(self._hashes)))
        pairs[little::2] = self._documents
        pairs[not little :: 2] = self._counts
        self._documents = documents = array("I")
        self._counts = counts = array("I")
        buckets = [[] for _ in range(1024)]
        # The shift gives -512 to 511, and a negative index counts from the end.
        for value, pair in zip(self._hashes, memoryview(pairs).cast("B").cast("Q")):
            buckets[value >> 54].append(value << 64 | pair)
        del pairs
        self._hashes = hashes = array("q")
        # Lowest hashes last, to take each bucket off the end and free it.
        buckets = buckets[511::-1] + buckets[:511:-1]
        while buckets:
            bucket = buckets.pop()
            bucket.sort()
            # Each integer as 16 bytes, from which slices take the three columns.
            columns = b"".join(
                [entry.to_bytes(16, byteorder, signed=True) for entry in bucket]
            )
            hashes.extend(array("q", columns)[little::2])
            columns = array("I", columns)
            documents.extend(columns[1 if little else 2 :: 4])
            counts.extend(columns[0 if little else 3 :: 4])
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
