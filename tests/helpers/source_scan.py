"""Skip source files that cannot hold what a test is looking for.

Parsing every module of the package takes seconds, reading them a tenth of
one. A rule about an *identifier* (a called method, an imported package) can
only be broken in a file that spells the identifier out: Python has no escapes
in names and does not join a name across lines. Its one freedom is that names
are compared after NFKC normalisation, which is applied here too.

Do not use this for a rule about string values: ``"sta" "tus"`` and
``"\\x73tatus"`` are the string ``status`` without containing the word.
"""

from __future__ import annotations

import unicodedata
from typing import Iterable


def names_any(source: str, identifiers: Iterable[str]) -> bool:
    """Whether ``source`` could use one of ``identifiers`` as a name."""
    if not source.isascii():
        source = unicodedata.normalize("NFKC", source)
    return any(identifier in source for identifier in identifiers)
