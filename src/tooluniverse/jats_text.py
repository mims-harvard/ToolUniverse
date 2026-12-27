"""Readable text of a journal article in JATS XML (PubMed Central's format).

Flattening the XML with ``itertext()`` changes numbers: "a score of 0 to 1" with
reference 22 raised behind it reads "0 to 122", and 10 with a raised -8 reads
"10-8". Here a reference is written ``[22]``, a footnote mark ``[note a]`` and
any other raised text ``^-8``. Tables become one line per row, with merged cells
repeated in every row and column they cover, under the table's name and column
headings and above its footnotes. What cannot be written, a table printed as a
picture for example, is named in its place, and "[…]" stands where text or rows
are left out.
"""

import math
import re
from collections import Counter
from typing import Dict, Iterable, Iterator, List, NamedTuple, Optional, Set, Tuple

_SKIPPED = frozenset(
    "ref-list media object-id tex-math annotation annotation-xml "
    "permissions alt-text long-desc processing-meta".split()
)
_BLOCKS = frozenset(
    "p title list list-item def-list def-item def term table-wrap table-wrap-group "
    "fig fig-group boxed-text disp-quote disp-formula disp-formula-group sec "
    "statement speech supplementary-material caption fn fn-group verse-group "
    "verse-line array table table-wrap-foot attrib preformat code subtitle".split()
)
_PICTURES = frozenset(["graphic", "inline-graphic"])
_NOTE_TYPES = frozenset(["fn", "table-fn"])
# Raised signs that are no exponent and no footnote mark.
_PLAIN_RAISED = frozenset(["®", "™", "©", "°", "º", "℃"])


_PICTURE = "[picture]"
_GAP = "[…]"
# Borders inside a table cell: of a paragraph or list item, and of a line.
_PART, _LINE = "\ue001", "\ue002"
# A bullet or number that stands alone in its paragraph or line.
_LABEL = re.compile(
    rf"(?:^|[{_PART}{_LINE}])\s*(?:[•·■□●○▪‣]|\((?:\d+|[a-z]|[ivx]+)\)|(?:\d+|[a-z])[.)])$"
)


class Row(NamedTuple):
    text: str
    # Rows this one cannot be understood without: rows across the table or with
    # only their first cell filled, and column headings inside the body.
    context: Tuple[int, ...]
    block: int  # the same for all rows beside one merged first cell
    # No value in it: a row across the table, one with only its first cell filled,
    # or one that may be a second row of headings.
    bare: bool = False


class Table(NamedTuple):
    head: List[str]  # name, caption and column headings
    notes: List[Tuple[Optional[str], str]]  # (mark, text); mark None: always shown
    rows: List[Row]


class Passage(NamedTuple):
    """A heading, paragraph or list item, or one row of a table."""

    text: str
    table: Optional[Table] = None
    row: int = 0
    intro: Tuple[int, ...] = ()  # passages a list item continues ("we advise:")
    path: Tuple[str, ...] = ()  # titles of the sections around it, the outer first
    heading: bool = False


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


def element_text(element) -> str:
    """The text of one element, an article's title for example, on one line."""
    return _Reader({}).inline(element)


def article_passages(article, everything: bool = False) -> List[Passage]:
    """Headings, paragraphs, list items, captions and table rows of an
    ``<article>`` in document order; references and back matter are left out.
    ``everything`` adds the abstract, first, and the appendices, last."""
    marks: Dict[str, str] = {}
    for xref in article.iter():
        if _name(xref) == "xref" and xref.get("ref-type") in _NOTE_TYPES:
            for rid in (xref.get("rid") or "").split():
                marks.setdefault(rid, _mark(_raw(xref)))
    reader = _Reader(marks, _page(article))
    if everything:
        for part in article.iterfind("front/article-meta/abstract"):
            reader.path = ("Abstract",)
            reader.block(part)
    for part in article:
        if _name(part) in ("body", "floats-group"):
            reader.section, reader.path = "", ()
            reader.block(part)
    if everything:
        for part in article.iterfind("back//app"):
            reader.section, reader.path = "", ()
            reader.block(part)
    return reader.passages


def _page(article) -> str:
    for number in article.iterfind("front/article-meta/article-id"):
        if number.get("pub-id-type") in ("pmcid", "pmc") and number.text:
            pmc_id = "PMC" + number.text.strip().upper().removeprefix("PMC")
            return f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmc_id}/"
    return ""


class _Reader:
    def __init__(self, marks: Dict[str, str], page: str = ""):
        self.page = page
        self.section = ""  # the last heading
        self.path: Tuple[str, ...] = ()  # titles of the sections around
        self.in_cell = False
        self.intro: Tuple[int, ...] = ()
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
            return self._rows(element, Table([], [], []), element.get("id"))
        title = element.find("title") if name in ("sec", "app") else None
        if title is not None:
            self.path += (self.inline(title),)
        parts: List[str] = []
        if name == "fn":
            mark, text = self._note(element)
            self._add(f"[note {mark}] {text}" if mark else text)
            return None
        self._walk(element, parts, split=True)
        text = _join(parts)
        if name == "title" and text:
            self.section = text
        self._add(text, heading=name == "title")
        return None

    def _add(self, text: str, heading: bool = False) -> None:
        if text:
            text = f"{self.label} {text}".strip()
            self.passages.append(Passage(text, None, 0, self.intro, self.path, heading))
            self.label = ""

    def _walk(self, element, parts: List[str], split: bool = False) -> None:
        """Append the element's text; with ``split`` a block inside ends the
        passage before it, without it is set off by a space."""
        parts.append(element.text or "")
        children = list(element)
        for place, child in enumerate(children):
            name = _name(child)
            if name == "sup" and _is_fraction(children[place : place + 2]):
                parts.append(f"{' ' if _last(parts).isdigit() else ''}{_raw(child)}")
            elif name == "tex-math":
                parts.append(" [formula] ")
            elif name in _SKIPPED or not name:
                pass
            elif name in _PICTURES and _name(element) == "fig":
                pass  # "Figure 1" says it
            elif split and name in _BLOCKS:
                self._add(_join(parts))
                parts.clear()
                outer, path = self.intro, self.path
                if name in ("list", "def-list"):
                    self.intro += self._introduction(_name(element))
                self.block(child)
                self.intro, self.path = outer, path
            elif name == "label" and split and not _join(parts):
                self.label = self.inline(child)
            elif name == "label":
                parts.append(f" {self.inline(child)} ")
            else:
                self._inline(child, name, parts)
            parts.append(child.tail or "")

    def _introduction(self, around: str) -> Tuple[int, ...]:
        """The passage a list goes on from: "we advise:", or the item around it."""
        last = self.passages[-1] if self.passages else None
        if last is None or last.table is not None or len(last.text) > 600:
            return ()
        if not (last.text.endswith(":") or around == "list-item"):
            return ()
        index = len(self.passages) - 1
        return () if index in self.intro else (index,)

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
            parts.append(f" {_LINE} " if self.in_cell else " ")
        elif name in _PICTURES:
            parts.append(f" {_PICTURE} ")
        elif name == "alternatives":
            # The same formula or table several times over: the first readable.
            for option in child:
                if _name(option) not in _SKIPPED and _raw(option):
                    self._inline(option, _name(option), parts)
                    break
            else:
                parts.append(f" {_PICTURE} ")
        elif name == "math":
            text = _formula(child).strip()
            apart = _last(parts).isdigit() and text[:1].isdigit()
            parts.append(f" {text}" if apart else text)
        elif name in _BLOCKS or name in ("tr", "td", "th"):
            border = f" {_PART} " if self.in_cell else " "
            parts.append(f"{border}{self.inline(child)}{border}")
        else:
            self._walk(child, parts)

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
            text = self.inline(sup).lstrip("^")
            if _last(parts).isdigit() and text.lower() in ("st", "nd", "rd", "th"):
                parts.append(text)
                return
            if re.search(r"(?:\d|\b[A-Za-z])\s+$", "".join(parts[-4:])):
                while parts and not parts[-1].strip():  # "10 <sup>9</sup>"
                    parts.pop()
                parts[-1] = parts[-1].rstrip()
            parts.append("^" + text + _END)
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
                elif name and name not in _SKIPPED and name not in _PICTURES:
                    notes.append((None, self.inline(child)))

        visit(wrap)
        notes = [note for note in notes if note[1]]
        head = [". ".join(n.rstrip(".") for n in names if n)] if any(names) else []
        for table in tables:
            self._rows(table, Table(list(head), notes, []), wrap.get("id"))
        if not tables:
            self._picture(head, notes, wrap.get("id"))

    def _picture(self, head, notes, anchor) -> None:
        """What is known of a table printed as a picture, and where to see it."""
        where = f": {self.page}{'#' + anchor if anchor else ''}" if self.page else ""
        name = "A table without a name"
        if self.section:
            name += f' in the section "{self.section}"'
        name = "\n".join(head) or name
        text = (
            f"{name}\n[This table is a picture, its content is not in this text{where}]"
        )
        about = Table([], [], [Row(text, (), 0)])
        about.rows.extend(
            Row(f"[note {m}] {t}" if m else t, (0,), k)
            for k, (m, t) in enumerate(notes, 1)
        )
        for k, row in enumerate(about.rows):
            self.passages.append(Passage(row.text, about, k, path=self.path))

    def _rows(self, table, about: Table, anchor: Optional[str]) -> None:
        rows = [row for row in table.iter() if _name(row) == "tr"]
        in_head = {
            id(row)
            for part in table.iter()
            if _name(part) == "thead"
            for row in part.iter()
        }
        if rows and not in_head:
            in_head = {id(rows[0])}
        grid = list(self._grid(rows))
        filled = [text for cells in grid for text, _ in cells if text]
        if filled and all(set(text.split()) == {_PICTURE} for text in filled):
            return self._picture(about.head, about.notes, anchor)
        covers = Counter(cells[0][1] for cells in grid if cells)
        groups: List[int] = []  # rows across the table, headings inside the body
        heads: List[int] = []
        lead = False  # whether the row before was one of them
        in_body = [id(row) not in in_head for row in rows]
        bare = _without_values(grid, in_body)
        for place, (row, cells) in enumerate(zip(rows, grid)):
            texts = [text for text, _ in cells]
            if not any(texts):
                continue
            across = len(cells) > 1 and len({origin for _, origin in cells}) == 1
            line = texts[0] if across else " | ".join(texts)
            if id(row) in in_head:
                about.head.append(line)
                continue
            alone = (
                len(cells) > 1
                and bool(texts[0])
                and not any(texts[1:])
                and covers[cells[0][1]] == 1
            )
            is_head = not across and not alone and _is_heading(row)
            if (across or alone or is_head) and not lead:
                groups = []
                if is_head:
                    heads = []
            context = tuple(sorted({*groups, *heads}))
            index = len(about.rows)
            if is_head:
                heads.append(index)
            elif across or alone:
                groups.append(index)
            lead = across or alone or is_head
            own = across or alone or is_head or place in bare
            about.rows.append(Row(line, context, cells[0][1], own))
            self.passages.append(Passage(line, about, index, path=self.path))
        if rows and not about.rows:
            self.passages.append(Passage("", about, path=self.path))
        return None

    def _cell(self, cell) -> str:
        """A cell's text; "10" and "5" in two paragraphs or lines are not "10 5"."""
        self.in_cell = True
        text = self.inline(cell)
        self.in_cell = False

        def border(found) -> str:
            before, after = text[: found.start()][-1:], text[found.end() :][:1]
            if not before or not after:
                return ""
            if after.isalpha() and _LABEL.search(text[: found.start()]):
                return " "
            if _PART in found[0]:
                parted = before not in ".;:,!?(/-–" and after not in ";,.:)/("
            else:  # a line may end anywhere, but then a number begins no new line
                parted = bool(re.match(r"[\w%)]", before)) and after in "0123456789<>≤≥"
            return "; " if parted else " "

        return re.sub(f" *[{_PART}{_LINE}][{_PART}{_LINE} ]*", border, text)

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
                text = self._cell(cell).replace("||", "‖").replace("|", "¦")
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


def _is_heading(row) -> bool:
    """Column headings inside the body: every filled cell is one, or is bold."""
    filled = [c for c in row if _name(c) in ("td", "th") and _raw(c)]
    return len(filled) > 1 and all(
        _name(cell) == "th"
        or any(_name(e) == "bold" and _raw(e) == _raw(cell) for e in cell.iter())
        for cell in filled
    )


_VALUE = re.compile(r"[<>≤≥~≈±+−–-]*\s*[\d.]*\d")
_BAND = re.compile(
    r".*\d.*\b(?:years?|yrs?|months?|mo|weeks?|wks?|days?|kg|g|m[lL]/min\S*)\W*"
)


def _without_values(grid, in_body: List[bool]) -> Set[int]:
    """Places of the body rows that hold no value, or that may be column headings
    although they hold numbers ("n = 15", "0-7 days"). Meant to find too many
    rather than too few: such rows are shown, never interpreted."""
    headings = {c[0][0] for c, body in zip(grid, in_body) if c and not body}
    quiet: Set[int] = set()
    maybe: Set[int] = set()
    filled = 0
    for place, cells in enumerate(grid):
        if not in_body[place] or not any(text for text, _ in cells):
            continue
        filled += 1
        name, first = cells[0]
        others = [text for text, cell in dict.fromkeys(cells) if cell != first]
        others = [text for text in others if re.search(r"\w", text)]
        if not others or (name and name in headings):
            quiet.add(place)
        elif not any(_VALUE.match(text) for text in others) or all(
            _BAND.fullmatch(text) for text in others
        ):
            maybe.add(place)
    # In a table of words, or of ages, such rows are the content itself.
    return quiet | maybe if len(maybe) * 3 <= filled else quiet


def _is_fraction(pair) -> bool:
    """<sup>1</sup>/<sub>2</sub>"""
    return (
        len(pair) == 2
        and _name(pair[1]) == "sub"
        and (pair[0].tail or "").strip() in ("/", "⁄")
        and _raw(pair[0]).isdigit()
    )


def _formula(node) -> str:
    """A MathML formula on one line: 10^9, (a+b)/2, x_1, √(x)."""
    name = _name(node)
    if not name or name in _SKIPPED or name == "mphantom":
        return ""
    if name in ("mi", "mn", "mo", "mtext", "ms"):
        text = "".join(node.itertext())
        text = text.strip() if name in ("mn", "mo") else re.sub(r"\s+", " ", text)
        return text.replace("\u2062", "·").replace("\u2061", "").replace("\u2063", ",")
    if name == "mspace":
        return " "
    kids = [_formula(kid) for kid in node if _name(kid)]
    if name.startswith(("msu", "munder", "mover")):
        kids = [kid.strip() for kid in kids]

    def one(text: str) -> str:
        text = text.strip()
        plain = re.fullmatch(r"[-−+]?[\w.%]*|\([^()]*\)", text)
        return text if plain else f"({text})"

    if name == "mfrac" and len(kids) == 2:
        return f"{one(kids[0])}/{one(kids[1])}"
    if name in ("msup", "mover") and len(kids) == 2:
        accent = {"^": "\u0302", "ˆ": "\u0302", "¯": "\u0304", "‾": "\u0304"}
        if name == "mover" and not re.search(r"\w", kids[1]):
            return kids[0] + accent.get(kids[1].strip(), kids[1])
        base = one(kids[0]) if len(node[0]) else kids[0]
        return f"{base}^{one(kids[1])}"
    if name in ("msub", "munder") and len(kids) == 2:
        return f"{kids[0]}_{one(kids[1])}"
    if name in ("msubsup", "munderover") and len(kids) == 3:
        return f"{kids[0]}_{one(kids[1])}^{one(kids[2])}"
    if name == "msqrt":
        return f"√({''.join(kids)})"
    if name == "mroot" and len(kids) == 2:
        return f"({kids[0]})^(1/{kids[1]})"
    if name == "mfenced":
        return f"{node.get('open', '(')}{','.join(kids)}{node.get('close', ')')}"
    if name == "mtr":
        return " ".join(kids).strip() + "; "
    out = ""
    for kid in kids:  # two numbers side by side are not one number
        out += f" {kid}" if out[-1:].isdigit() and kid[:1].isdigit() else kid
    return out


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
    if not before or before[-1].isspace() or before[-1] in f"([–—-/{_PART}{_LINE}":
        return False
    return before.rfind("(") <= before.rfind(")") and (
        before.rfind("[") <= before.rfind("]")
    )


# ------------------------------------------------------------------ output
def render(passages: List[Passage], shown: Optional[Set[int]] = None) -> str:
    """Passages as text, all or the ``shown`` ones with a mark at every gap; each
    table with its name, headings and the footnotes its shown rows point to."""
    out: List[str] = []
    following = 0  # the passage after the last one shown
    i = 0
    while i < len(passages):
        table, end = passages[i].table, i + 1
        while table is not None and end < len(passages):
            if passages[end].table is not table:
                break
            end += 1
        here = [k for k in range(i, end) if shown is None or k in shown]
        if here:
            if out and following < i:
                out.append(_GAP)
            following = end
            if table is None:
                out.append(passages[i].text)
            else:
                out.append(_table_text(table, [passages[k].row for k in here]))
        i = end
    if out and following < len(passages) and out[-1].endswith(":"):
        out.append(_GAP)
    return "\n\n".join(out)


def _table_text(table: Table, shown: List[int]) -> str:
    lines = table_lines(table, shown)
    return "\n".join([*lines, *table_notes(table, lines)])


def table_lines(table: Table, shown: Optional[Iterable[int]] = None) -> List[str]:
    """A table's name, column headings and rows, all or the ``shown`` ones, in
    their printed order with a mark at every gap."""
    lines, following = list(table.head), 0
    for k in range(len(table.rows)) if shown is None else sorted(shown):
        if k > following:
            lines.append(_GAP)
        lines.append(table.rows[k].text)
        following = k + 1
    if following < len(table.rows):
        lines.append(_GAP)
    return lines


def table_notes(table: Table, lines: List[str]) -> List[str]:
    """The footnotes that ``lines`` of the table point to, and those without a mark."""
    text, notes = "\n".join(lines), []
    for mark, note in table.notes:
        if mark is None:
            notes.append(note)
        elif re.search(rf"\[note [^\]]*{re.escape(mark)}[^\]]*\]", text):
            notes.append(f"[note {mark}] {note}")
    return notes


def rows_above(table: Table, row: int) -> Set[int]:
    """The rows needed to read ``row``: every one above it that holds no value, and
    the one that names it if its first cell is empty. Which of them it belongs to
    is not said in the XML, so none is left out."""
    needed = {k for k in range(row) if table.rows[k].bare}
    k = row
    while k and table.rows[k].text.startswith(" | "):
        k -= 1
        needed.add(k)
    return needed


def cut(text: str, limit: int, end: bool = True) -> str:
    """``text`` cut to about ``limit`` characters, its beginning or with
    ``end=False`` its end, and "[…]" for the rest. The cut never falls inside a
    number or range, or between a number and its unit."""
    if len(text) <= limit:
        return text
    spaces = [found.start() for found in re.finditer(r"\s", text)]
    if end:
        near = [k for k in reversed(spaces) if limit // 2 < k <= limit]
    else:
        near = [k for k in spaces if len(text) - limit <= k < len(text) - limit // 2]
    good = (
        k
        for k in near
        if not re.search(r"[\d<>≤≥=±×/^–−-]$", text[:k])
        and not re.match(r"[<>≤≥=±×/^–−-]", text[k + 1 :])
    )
    at = next(good, near[0] if near else limit if end else len(text) - limit)
    return f"{text[:at]} {_GAP}" if end else f"{_GAP} {text[at:].lstrip()}"


_STOP_WORDS = frozenset(
    "a an and are as at be by for from how in is it of on or that the this to use "
    "using was what when which with".split()
)
_CANDIDATES = 200


def search_words(query: str) -> Set[str]:
    """The words of a query that are looked for; common ones are not."""
    return {w for w in re.findall(r"\w+", query.lower()) if w not in _STOP_WORDS}


def _pattern(word: str):
    """The word, its beginning, and its simple forms: dose, doses, dosing."""
    ending = re.search(r"(?:ing|ed|es|s|e)$", word)
    stem = word[: ending.start()] if ending else word
    if not ending or len(stem) < 3 or word.endswith("ss"):
        return re.compile(rf"\b{re.escape(word)}")
    forms = (
        r"(?:e|es|ed|ing|ings|age|ages)" if word[-1] == "e" else r"(?:e|es|ed|ing|s)?"
    )
    return re.compile(rf"\b(?:{re.escape(word)}|{re.escape(stem)}{forms}\b)")


def select(passages: List[Passage], query: str, max_chars: int) -> Tuple[str, int]:
    """The passages that hold most of the query's words, in document order, and
    the number of further ones there was no room for.

    A word counts more the rarer it is in the article. A table row is judged with
    its headings, but one of the words must stand in the row or the rows it
    depends on. A table comes whole if there is room, otherwise the row with the
    rows it depends on and its neighbours. Returns ("", 0) when nothing is found.
    """
    patterns = {w: _pattern(w) for w in search_words(query)}
    heads: Dict[int, set] = {}

    def held(text: str) -> set:
        text = text.lower()
        return {w for w, pattern in patterns.items() if pattern.search(text)}

    found = []
    for passage in passages:
        table = passage.table
        if table is None or not table.rows:
            found.append(held(passage.text))
            continue
        context = [table.rows[k].text for k in table.rows[passage.row].context]
        own = held(" ".join([passage.text, *context]))
        if own:
            if id(table) not in heads:
                heads[id(table)] = held(" ".join(table.head))
            own |= heads[id(table)]
        found.append(own)
    weight = {
        w: math.log((len(passages) + 1) / (sum(w in f for f in found) + 1)) + 0.5
        for w in patterns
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
    chosen: Set[int] = set()
    for i in order[:_CANDIDATES]:
        if i in chosen:
            continue
        for more in _with_company(passages[i], i):
            if len(render(passages, chosen | more)) <= max_chars:
                chosen |= more
                break
    if order and not chosen:
        text = render(passages, _with_company(passages[order[0]], order[0])[-1])
        return cut(text, max_chars - len(_GAP) - 1), len(order) - 1
    return render(passages, chosen), sum(i not in chosen for i in order)


def _with_company(passage: Passage, index: int) -> List[Set[int]]:
    """What to show for a passage that was found, the fullest first."""
    if passage.table is None:
        return [{index, *passage.intro}, {index}]
    rows = passage.table.rows
    if not rows:
        return [{index}]
    row, first = passage.row, index - passage.row

    def places(wanted) -> Set[int]:
        needed = {k for r in wanted for k in (r, *rows[r].context)}
        return {first + k for k in needed}

    beside = [k for k, other in enumerate(rows) if other.block == rows[row].block]
    around = range(max(0, row - 1), min(len(rows), row + 2))
    return [places(range(len(rows))), places({*beside, *around}), places([row])]
