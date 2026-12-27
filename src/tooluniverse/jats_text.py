"""Readable text of a journal article in JATS XML (PubMed Central's format).

Flattening the XML with ``itertext()`` changes numbers: "a score of 0 to 1" with
reference 22 raised behind it reads "0 to 122", and 10 with a raised -8 reads
"10-8". Here a reference is written ``[22]``, a footnote mark ``[note a]`` and
any other raised text ``^-8``. Tables become one line per row, with merged cells
repeated in every row and column they cover, under the table's name and column
headings and above its footnotes.
"""

import math
import re
from typing import Dict, Iterator, List, NamedTuple, Optional, Tuple

_SKIPPED = frozenset(
    "ref-list graphic media inline-graphic object-id tex-math annotation "
    "annotation-xml permissions alt-text long-desc processing-meta".split()
)
_BLOCKS = frozenset(
    "p title list list-item def-list def-item def term table-wrap table-wrap-group "
    "fig fig-group boxed-text disp-quote disp-formula disp-formula-group sec "
    "statement speech supplementary-material caption fn fn-group verse-group "
    "verse-line array table table-wrap-foot attrib preformat code subtitle".split()
)
_NOTE_TYPES = frozenset(["fn", "table-fn"])
# Raised signs that are no exponent and no footnote mark.
_PLAIN_RAISED = frozenset(["®", "™", "©", "°", "º", "℃"])


class Table(NamedTuple):
    """What the rows of a table need beside them to be understood."""

    head: List[str]  # name, caption and column headings
    notes: List[Tuple[Optional[str], str]]  # (mark, text); mark None: always shown


class Passage(NamedTuple):
    text: str
    table: Optional[Table] = None
    group: str = ""  # the row across the whole table that stands above this row


def _name(element) -> str:
    """Tag without namespace; comments and instructions have none."""
    return element.tag.rsplit("}", 1)[-1] if isinstance(element.tag, str) else ""


def _raw(element) -> str:
    return " ".join("".join(element.itertext()).split())


# Set behind "[22]" and "^8": becomes a space where a word or number follows.
_END = "\ue000"


def _join(parts: List[str]) -> str:
    text = re.sub(rf"\](?:{_END})+(?=[^\W_])", "] ", "".join(parts))
    text = re.sub(rf"(?:{_END})+(?=\d)", " ", text)
    return " ".join(text.replace(_END, "").split())


def _mark(text: str) -> str:
    """A footnote mark; "||" is a mark too, and the bar parts table cells."""
    return text.strip("[]() ").replace("||", "‖").replace("|", "¦")


def _reference(text: str) -> str:
    return f" [{text.strip('[]() ')}]{_END}"


def _footnote(text: str) -> str:
    return f" [note {_mark(text)}]{_END}"


def article_passages(article) -> List[Passage]:
    """Headings, paragraphs, list items, captions and table rows of an
    ``<article>`` in document order; references and back matter are left out."""
    marks: Dict[str, str] = {}
    for xref in article.iter():
        if _name(xref) == "xref" and xref.get("ref-type") in _NOTE_TYPES:
            for rid in (xref.get("rid") or "").split():
                marks.setdefault(rid, _mark(_raw(xref)))
    reader = _Reader(marks)
    for part in article:
        if _name(part) in ("body", "floats-group"):
            reader.block(part)
    return reader.passages


class _Reader:
    def __init__(self, marks: Dict[str, str]):
        self.marks = marks  # footnote id -> the mark that points to it
        self.passages: List[Passage] = []
        self.label = ""  # "2.1" or "3." of the heading or list item that follows

    # -------------------------------------------------------------- blocks
    def block(self, element) -> None:
        """Add the passages of a block; text around nested blocks is its own."""
        name = _name(element)
        if name == "table-wrap":
            return self._table_wrap(element)
        if name in ("table", "array"):
            return self._rows(element, Table([], []))
        parts: List[str] = []
        if name == "fn":
            mark, text = self._note(element)
            self._add(f"[note {mark}] {text}" if mark else text)
            return None
        self._walk(element, parts, split=True)
        self._add(_join(parts))
        return None

    def _add(self, text: str) -> None:
        if text:
            self.passages.append(Passage(f"{self.label} {text}".strip()))
            self.label = ""

    def _walk(self, element, parts: List[str], split: bool = False) -> None:
        """Append the element's text; with ``split`` a block inside ends the
        passage before it, without it is set off by a space."""
        parts.append(element.text or "")
        for child in element:
            name = _name(child)
            if name in _SKIPPED or not name:
                pass
            elif split and name in _BLOCKS:
                self._add(_join(parts))
                parts.clear()
                self.block(child)
            elif name == "label" and split and not _join(parts):
                self.label = self.inline(child)
            elif name == "label":
                parts.append(f" {self.inline(child)} ")
            else:
                self._inline(child, name, parts)
            parts.append(child.tail or "")

    # -------------------------------------------------------------- inline
    def inline(self, element) -> str:
        parts: List[str] = []
        self._walk(element, parts)
        return _join(parts)

    def _inline(self, child, name: str, parts: List[str]) -> None:
        if name == "xref":
            self._xref(child, parts)
        elif name == "sup":
            self._raised(child, parts)
        elif name == "sub":
            text = self.inline(child)
            before = _last(parts)
            parts.append(
                f"_{text}" if before.isdigit() and text[:1].isdigit() else text
            )
        elif name in ("break", "br"):
            parts.append(" ")
        elif name == "alternatives":
            # The same formula or table several times over: the first readable.
            for option in child:
                if _name(option) not in _SKIPPED and _raw(option):
                    self._inline(option, _name(option), parts)
                    break
        elif name in ("msup", "msub", "msubsup", "mfrac"):
            self._formula(child, name, parts)
        elif name in _BLOCKS or name in ("tr", "td", "th"):
            parts.append(f" {self.inline(child)} ")
        else:
            self._walk(child, parts)

    def _formula(self, element, name: str, parts: List[str]) -> None:
        terms = [self.inline(term) for term in element if _name(term)]
        if name == "mfrac" and len(terms) == 2:
            parts.append(f"({terms[0]})/({terms[1]})")
        elif name == "msub":
            parts.append("_".join(terms))
        elif name == "msubsup" and len(terms) == 3:
            parts.append(f"{terms[0]}_{terms[1]}^{terms[2]}")
        else:
            parts.append("^".join(terms))

    def _xref(self, xref, parts: List[str]) -> None:
        text = _raw(xref)
        kind = xref.get("ref-type")
        if not text:
            return
        if kind in _NOTE_TYPES:
            parts.append(_footnote(text))
        elif kind == "bibr" and (
            any(_name(e) == "sup" for e in xref.iter())
            or (text[0].isdigit() and _touches_text(parts))
        ):
            parts.append(_reference(text))
        else:
            self._walk(xref, parts)
            if kind == "bibr":  # "[1" and "2]" side by side are not reference 12
                parts.append(_END)

    def _raised(self, sup, parts: List[str]) -> None:
        text = _raw(sup)
        kinds = {
            e.get("ref-type") for e in sup.iter() if _name(e) == "xref" and _raw(e)
        }
        if not text:
            return
        between = _last(parts) == "]" and not re.search(r"[\w*†‡§¶#+−-]", text)
        if text in _PLAIN_RAISED or between:  # "[1]" and ",", then "[2]"
            parts.append(text)
        elif not kinds & ({"bibr"} | _NOTE_TYPES):
            parts.append("^" + self.inline(sup).lstrip("^") + _END)
        elif len(kinds) == 1 and not re.search(r"\w", sup.text or ""):
            parts.append(_reference(text) if "bibr" in kinds else _footnote(text))
        else:  # an exponent and a reference, or a reference and a footnote mark
            own = (sup.text or "").strip(" ,;")
            if own:
                parts.append("^" + own + _END)
            for xref in sup.iter():
                if _name(xref) == "xref" and _raw(xref):
                    noted = xref.get("ref-type") in _NOTE_TYPES
                    parts.append((_footnote if noted else _reference)(_raw(xref)))
                    if re.search(r"\w", xref.tail or ""):
                        parts.append(f" ^{(xref.tail or '').strip(' ,;')}{_END}")

    # -------------------------------------------------------------- tables
    def _note(self, fn) -> Tuple[Optional[str], str]:
        """(mark, text) of a footnote; the mark as the rows show it."""
        text = self.inline(fn).replace("||", "‖")
        mark = self.marks.get(fn.get("id") or "")
        if mark:
            sign = re.escape(mark)
            own = re.match(rf"\^{sign}\s*|\W?{sign}(?!\w)\W?\s*", text)
            return mark, text[own.end() :] if own else text
        return None, text

    def _table_wrap(self, wrap) -> None:
        names: List[str] = []
        notes: List[Tuple[Optional[str], str]] = []
        tables = []

        def visit(element):
            for child in element:
                name = _name(child)
                if name in ("table", "array"):
                    tables.append(child)
                elif name == "alternatives":
                    visit(child)
                elif name in ("label", "caption"):
                    names.append(self.inline(child))
                elif name == "table-wrap-foot":
                    for part in child:
                        inner = _name(part)
                        if inner == "fn-group":
                            notes.extend(self._note(fn) for fn in part if _name(fn))
                        elif inner == "fn":
                            notes.append(self._note(part))
                        elif inner and inner not in _SKIPPED:
                            notes.append((None, self.inline(part)))
                elif name and name not in _SKIPPED:
                    notes.append((None, self.inline(child)))

        visit(wrap)
        notes = [note for note in notes if note[1]]
        head = [". ".join(n.rstrip(".") for n in names if n)] if any(names) else []
        if not tables:  # printed as a picture
            self.passages.extend(Passage(t) for t in head)
            self.passages.extend(
                Passage(f"[note {m}] {t}" if m else t) for m, t in notes
            )
        for table in tables:
            self._rows(table, Table(list(head), notes))

    def _rows(self, table, about: Table) -> None:
        in_head = {
            id(row)
            for part in table.iter()
            if _name(part) == "thead"
            for row in part.iter()
            if _name(row) == "tr"
        }
        rows = [row for row in table.iter() if _name(row) == "tr"]
        if rows and not in_head:
            in_head = {id(rows[0])}
        group = ""
        for row, cells in zip(rows, self._grid(rows)):
            texts = [text for text, _ in cells]
            if not any(texts):
                continue
            across = len(cells) > 1 and len({origin for _, origin in cells}) == 1
            line = texts[0] if across else " | ".join(texts)
            if id(row) in in_head:
                about.head.append(line)
            elif across:
                group = line
                self.passages.append(Passage(line, about))
            else:
                self.passages.append(Passage(line, about, group))
        if rows and all(id(row) in in_head for row in rows):
            self.passages.append(Passage("", about))

    def _grid(self, rows) -> Iterator[List[Tuple[str, int]]]:
        """Rows of (text, cell number); a merged cell is in every place it covers."""
        number = 0
        held: Dict[int, List] = {}  # column -> [rows still covered, text, number]
        for row in rows:
            line: Dict[int, Tuple[str, int]] = {}
            for column, cell in list(held.items()):
                line[column] = (cell[1], cell[2])
                cell[0] -= 1
                if not cell[0]:
                    del held[column]
            column = 0
            for cell in row:
                if _name(cell) not in ("td", "th"):
                    continue
                number += 1
                text = self.inline(cell).replace("||", "‖").replace("|", "¦")
                while column in line:
                    column += 1
                for _ in range(_span(cell, "colspan")):
                    if column in line:  # the table overlaps itself
                        break
                    line[column] = (text, number)
                    if _span(cell, "rowspan") > 1:
                        held[column] = [_span(cell, "rowspan") - 1, text, number]
                    column += 1
            width = max(line, default=-1) + 1
            yield [line.get(k, ("", -k - 1)) for k in range(width)]


def _span(cell, name: str) -> int:
    try:
        return max(1, min(int(cell.get(name) or 1), 1000))
    except ValueError:
        return 1


def _last(parts: List[str]) -> str:
    for part in reversed(parts):
        if part.rstrip(_END):
            return part.rstrip(_END)[-1]
    return ""


def _touches_text(parts: List[str]) -> bool:
    """True where a reference number would run into the text before it, as in
    "studies,20,23"; not in "(20,23)" and "refs. 20"."""
    before = "".join(parts[-90:]).rstrip(_END)[-400:]
    if not before or before[-1].isspace() or before[-1] in "([–—-/":
        return False
    return before.rfind("(") <= before.rfind(")") and (
        before.rfind("[") <= before.rfind("]")
    )


# ------------------------------------------------------------------ output
def render(passages: List[Passage]) -> str:
    """Passages as text: every table with its name, headings, and the footnotes
    its shown lines point to."""
    out: List[str] = []
    i = 0
    while i < len(passages):
        table = passages[i].table
        if table is None:
            out.append(passages[i].text)
            i += 1
            continue
        lines, group = list(table.head), ""
        while i < len(passages) and passages[i].table is table:
            row = passages[i]
            if row.group and row.group != group:
                lines.append(row.group)
            group = row.group or row.text
            if row.text:
                lines.append(row.text)
            i += 1
        shown = "\n".join(lines)
        for mark, note in table.notes:
            if mark is None:
                lines.append(note)
            elif re.search(rf"\[note [^\]]*{re.escape(mark)}[^\]]*\]", shown):
                lines.append(f"[note {mark}] {note}")
        out.append("\n".join(lines))
    return "\n\n".join(out)


_STOP_WORDS = frozenset(
    "a an and are as at be by for from in is of on or the to use using with".split()
)
_CANDIDATES = 200


def select(passages: List[Passage], query: str, max_chars: int) -> str:
    """The passages that hold most of the query's words, in document order.

    A word counts more the rarer it is in the article. A table row is judged
    with its headings, but one of the words must stand in the row or its group.
    Returns "" when no passage holds any.
    """
    words = {w for w in re.findall(r"\w+", query.lower()) if w not in _STOP_WORDS}
    patterns = {w: re.compile(rf"\b{re.escape(w)}") for w in words}
    heads: Dict[int, set] = {}

    def held(text: str) -> set:
        text = text.lower()
        return {w for w, pattern in patterns.items() if pattern.search(text)}

    found = []
    for passage in passages:
        own = held(f"{passage.text} {passage.group}")
        if own and passage.table is not None:
            key = id(passage.table)
            if key not in heads:
                heads[key] = held(" ".join(passage.table.head))
            own |= heads[key]
        found.append(own)
    weight = {
        w: math.log((len(passages) + 1) / (sum(w in f for f in found) + 1)) + 0.5
        for w in words
    }
    # A long passage holds more words by chance and takes the room of others.
    score = [
        sum(weight[w] for w in f) / (1 + len(p.text) / 2000)
        for f, p in zip(found, passages)
    ]
    least = 0.4 * max(score, default=0)
    order = sorted(
        (i for i, value in enumerate(score) if value and value >= least),
        key=lambda i: (-score[i], i),
    )
    chosen: List[int] = []
    for i in order[:_CANDIDATES]:
        trial = sorted([*chosen, i])
        if len(render([passages[k] for k in trial])) <= max_chars:
            chosen = trial
    if not chosen and order:
        return render([passages[order[0]]])[:max_chars]
    return render([passages[k] for k in chosen])
