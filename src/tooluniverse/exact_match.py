"""Take the record a name belongs to, never the first one a search returns.

A free-text search answers "insulin" with insulin degludec and "HCC" with the
cell line HCC-15. A tool that looks a name up through such a search may use a
record only when the name is that record's own and nobody else's; otherwise the
caller has to say which one is meant, and is given the candidates to choose from.
"""

from typing import Any, Callable, Iterable, List, Sequence, Tuple, Union

CANDIDATES_NAMED = 10


class NotOneRecord(ValueError):
    """The name belongs to no record, or to several; the message names them."""


def the_one_named(
    name: str,
    records: Iterable[Any],
    names_of: Sequence[Callable[[Any], Iterable[Any]]],
    *,
    id_of: Callable[[Any], Any],
    describe: Callable[[Any], str],
    what: str,
    pass_instead: Union[str, Callable[[List[Any]], str]],
) -> Tuple[Any, int]:
    """``(record, level)`` of the one record called exactly ``name``.

    ``names_of`` lists the kinds of name a record has, the strongest first (its
    own name before a synonym); ``level`` says which kind matched. Case and outer
    spaces do not count. ``pass_instead`` ends the error: a text, or a function of
    the records that share the name (none when no name matched). Records with the same ``id_of`` are one record. Raises
    ``NotOneRecord`` when no name, or the names of several records, match.
    """
    records = list(records)
    advice = pass_instead if callable(pass_instead) else lambda _: pass_instead
    wanted = str(name).strip().casefold()
    for level, names in enumerate(names_of):
        found = {}
        for record in records:
            if wanted in {str(n).strip().casefold() for n in names(record) if n}:
                found.setdefault(id_of(record), record)
        if len(found) == 1:
            return next(iter(found.values())), level
        if found:
            raise NotOneRecord(
                f"'{name}' is a name of {len(found)} {what}: "
                f"{_listed(found.values(), describe)}. {advice(list(found.values()))}"
            )
    message = f"'{name}' is not the exact name of any of the {what} found"
    if records:
        message += f". The search for it returned: {_listed(records, describe)}"
    raise NotOneRecord(f"{message}. {advice([])}")


def _listed(records: Iterable[Any], describe: Callable[[Any], str]) -> str:
    labels = list(dict.fromkeys(describe(record) for record in records))
    text = "; ".join(labels[:CANDIDATES_NAMED])
    more = len(labels) - CANDIDATES_NAMED
    return f"{text}; and {more} more" if more > 0 else text
