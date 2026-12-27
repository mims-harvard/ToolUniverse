"""
PMC_search_fulltext: passages answering a clinical question from the full text
(text and tables) of open-access articles in PubMed Central, in one call.

The other literature tools return search hits with abstracts, or the text of
one article the caller already chose. Specific clinical facts (a dose in a
patient group, a dosing interval, a limit) are usually in the body or a table
of a dosing, pharmacokinetic or guideline article, not in its abstract. This
tool:

  * splits the query into medicines, topic words (patient group, condition)
    and aspect words (dose, interval, monitoring ...); numbers and units are
    not searched;
  * searches PubMed Central (open-access subset) for each named medicine
    separately (at most MAX_MEDICINES) with the topic words, first in
    title/abstract, then relaxing step by step (topic words anywhere, fewer
    topic words, review/guideline articles only); without a medicine, the topic
    words alone;
  * ranks each medicine's candidates by BM25 of the query words over their
    PubMed title and abstract (an article not about a named patient group is
    ranked down; reviews and guidelines are raised), medicines taking turns;
  * reads the full text (JATS XML; NCBI efetch, then Europe PMC) of up to
    ``max_articles`` articles within a time budget and splits it into
    sentences (with their neighbours) and table rows (each row with the
    table's caption and column headings as "heading: cell" pairs; a small
    table is kept whole; abbreviations the table footnote defines count as
    their expansions);
  * ranks all passages together with BM25 over canonical word stems; a
    passage must name a searched medicine when the query names one, and be
    about the patient group the query names (the passage, its neighbours or
    its article title); a passage holding a dose is preferred for a dosing
    question; at most PER_ARTICLE passages per article, MAX_PASSAGES in all,
    medicines taking turns.

NCBI's request rate is shared with every other NCBI tool of the process. No
article, drug or condition is named in this code.
"""

import math
import re
import time
import xml.etree.ElementTree as ET

import requests

from .base_tool import BaseTool
from .clinical_query_terms import (
    CLASS_WORDS,
    DOSE_ASPECT_WORDS,
    DOSE_PATTERN,
    POPULATION_STEMS,
    clinical_terms,
    has_population_sign,
    parse_clinical_query,
)
from .credentials import get_credential
from .ncbi_eutils_tool import wait_for_ncbi
from .tool_registry import register_tool

ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
EUROPEPMC_FULLTEXT_URL = (
    "https://www.ebi.ac.uk/europepmc/webservices/rest/%s/fullTextXML"
)
FILTER_OPEN_ACCESS = '"open access"[filter]'
FILTER_REVIEW = (
    '(review[pt] OR guideline[pt] OR "practice guideline"[pt] OR '
    '"systematic review"[pt])'
)
REVIEW_TYPES = (
    "Review",
    "Practice Guideline",
    "Guideline",
    "Systematic Review",
    "Meta-Analysis",
    "Consensus Development Conference",
)

SEARCH_TIMEOUT = 30
NCBI_FETCH_TIMEOUT = 30
EUROPEPMC_FETCH_TIMEOUT = 6
SEARCH_SECONDS = 35  # no further search starts after this
BUDGET_SECONDS = 110  # no further article is fetched after this
MAX_MEDICINES = 3
POOL_PER_SEARCH = 25
DEFAULT_ARTICLES = 6
MAX_ARTICLES = 10
MAX_PASSAGES = 10
PER_ARTICLE = 3
TEXT_CHARS = 700
TABLE_CHARS = 1600  # a table up to this size is one passage
CONTEXT_CHARS = 300
BM25_K1, BM25_B = 1.2, 0.75
TABLE_BM25_B = 0.3  # long table passages are not penalised as much

# Search equivalents of general clinical-population words.
_SEARCH_EQUIVALENTS = (
    ("neonat*", "newborn*", "infant*"),
    ("preterm", "premature"),
    ("pediatric*", "paediatric*", "child*"),
    ("elderly", "older", "geriatric*", "aged"),
    ("pregnan*",),
    ("renal", "kidney", "ckd"),
    ("hepatic", "liver"),
    ("cardiac", "heart"),
)
_SEARCH_EQUIVALENT_OF = {
    word.rstrip("*"): group for group in _SEARCH_EQUIVALENTS for word in group
}
# Sections of an article that describe how it was made, not what it found.
_METHODS_HEADING = re.compile(
    r"\b(method|search strateg|literature search|evidence acquisition|data (?:source|extraction|"
    r"collection)|study selection|eligibility|inclusion|exclusion|statistical analys|"
    r"risk of bias|quality assessment|keyword|abbreviation|funding|conflict|author|"
    r"acknowledg|disclosure|supplementary)",
    re.I,
)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?;])\s+(?=[A-Z(\[])")
_TABLE_ABBREVIATION = re.compile(
    r"\b([A-Za-z][A-Za-z0-9/]{0,9})\s*[,=:]\s*([a-z][a-z \-]{3,60}?)(?=\s*[;.]|$)"
)

# A fetch that failed because of the service, not because the article has no
# open full text.
_SERVICE_FAILURE = re.compile(r"HTTP (?:4(?:03|08|29)|5\d\d)|Timeout|Error|Exception")


def _search_stem(word):
    for suffix in (
        "isers",
        "izers",
        "iser",
        "izer",
        "ism",
        "ing",
        "ers",
        "er",
        "es",
        "ed",
        "s",
    ):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _topic_clause(word, field):
    """Search clause for a topic word: its general equivalents, else the word
    quoted (hyphenated), its stem with a wildcard (5+ letters), or the word."""
    word = word.replace("/", " ")
    stem = _search_stem(word.replace("-", ""))
    key = next(
        (k for k in _SEARCH_EQUIVALENT_OF if word.startswith(k) or stem.startswith(k)),
        None,
    )
    if key:
        forms = list(_SEARCH_EQUIVALENT_OF[key])
    elif "-" in word or " " in word:
        forms = ['"%s"' % word]
    elif len(stem) >= 5 and stem != word:
        forms = [stem + "*"]
    else:
        forms = [word]
    return _any_of(forms, field)


def _medicine_clause(names, field):
    return _any_of(['"%s"' % n if " " in n or "-" in n else n for n in names], field)


def _any_of(forms, field):
    tagged = ["%s[%s]" % (f, field) if field else f for f in forms]
    return tagged[0] if len(tagged) == 1 else "(%s)" % " OR ".join(tagged)


def _sentences(text):
    return [s.strip() for s in _SENTENCE_BREAK.split(text) if s and len(s.strip()) > 2]


def _element_text(el):
    """Text of an element without the bracketed citation numbers that
    bibliography cross-references leave behind."""
    for node in el.iter("xref"):
        if node.get("ref-type") == "bibr":
            for child in list(node):
                node.remove(child)
            node.text = ""
    return re.sub(r"\s*[\[(]\s*[,–\-\s]*[\])]", "", _plain_text(el))


def _plain_text(el):
    """An element's text on one line. A superscript is written with '^', since
    10<sup>9</sup>/L would otherwise read "109/L" and a dose with footnote 1
    ten times the dose; TeX source next to a formula is left out."""
    parts = []

    def walk(node):
        if node.tag == "tex-math":
            return
        start = len(parts)
        if node.text:
            parts.append(node.text)
        for child in node:
            walk(child)
            if child.tail:
                parts.append(child.tail)
        if node.tag != "sup":
            return
        raised = "".join(parts[start:]).strip()
        before = next((p.rstrip() for p in reversed(parts[:start]) if p.strip()), "")
        if not re.search(r"[A-Za-z0-9]", raised) or not before[-1:].isalnum():
            return
        if before[-1:].isdigit() and raised.lower() in ("st", "nd", "rd", "th"):
            return
        while start and not parts[start - 1].strip():
            start -= 1
        parts[start - 1] = parts[start - 1].rstrip()
        parts[start:] = ["^" + raised]

    walk(el)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _article_meta(root):
    def first(path):
        el = root.find(path)
        return _plain_text(el) if el is not None else None

    return {
        "title": first(".//article-meta//article-title"),
        "journal": first(".//journal-title"),
    }


def _paragraphs(root):
    """(section heading, paragraph text) of the abstract and body; methods-type
    sections and keyword lists are skipped."""
    out = []
    for abstract in root.findall(".//article-meta/abstract"):
        for p in abstract.iter("p"):
            text = _element_text(p)
            if text and not re.match(r"(?i)\s*(key ?words?|abbreviations?)\s*:", text):
                out.append(("Abstract", text))

    def walk(el, heading):
        for child in el:
            if child.tag == "sec":
                title = child.find("title")
                h = _plain_text(title) if title is not None else heading
                if h and _METHODS_HEADING.search(h):
                    continue
                walk(child, h or heading)
            elif child.tag == "p":
                text = _element_text(child)
                if text:
                    out.append((heading, text))
            elif child.tag == "list":
                for item in child.iter("p"):
                    text = _element_text(item)
                    if text:
                        out.append((heading, text))
            elif child.tag in ("boxed-text", "disp-quote"):
                walk(child, heading)

    body = root.find(".//body")
    if body is not None:
        walk(body, None)
    return out


def _span(cell, name):
    try:
        return max(1, min(int(cell.get(name) or 1), 200))
    except ValueError:
        return 1


def _table_grid(table):
    """The rows of one <table> as (is heading row, cells), each cell a
    (text, first column) tuple in every column and row it spans, so that a
    value stays under its own heading."""
    parent_of = {child: parent for parent in table.iter() for child in parent}
    spans, grid = {}, []  # column -> [rows left, cell]
    for tr in table.iter("tr"):
        cells = [c for c in tr if c.tag in ("td", "th")]
        if not cells:
            continue
        row, column = {}, 0

        def fill():
            nonlocal column
            while column in spans:
                left, cell = spans[column]
                row[column] = cell
                spans[column] = [left - 1, cell]
                if left <= 1:
                    del spans[column]
                column += 1

        for c in cells:
            fill()
            cell, rows = (_plain_text(c), column), _span(c, "rowspan")
            for _ in range(_span(c, "colspan")):
                row[column] = cell
                if rows > 1:
                    spans[column] = [rows - 1, cell]
                column += 1
        for column in sorted(k for k in spans if k not in row):
            fill()
        parent = parent_of.get(tr)
        is_heading = (parent is not None and parent.tag == "thead") or all(
            c.tag == "th" for c in cells
        )
        grid.append(
            (is_heading, [row.get(k, ("", k)) for k in range(max(row, default=-1) + 1)])
        )
    return grid


def _table_rows(table):
    """The body rows of one <table> as text, "column heading: cell" pairs. A
    row holding one cell across the table ("Children") heads the rows below."""
    headings, rows, group, empty_group = [], [], "", False
    for is_heading, cells in _table_grid(table):
        texts = list(dict.fromkeys(c for c in cells if c[0]))
        if not texts:
            continue
        if is_heading and not rows:
            headings += [[] for _ in range(len(cells) - len(headings))]
            for k, (text, _first) in enumerate(cells):
                if text and text not in headings[k]:
                    headings[k].append(text)
            continue
        if len(texts) == 1 and len(cells) > 1 and cells[0] == cells[-1]:
            if empty_group:
                rows.append(group)
            group, empty_group = texts[0][0], True
            continue
        pairs = []
        for cell in texts:
            over = list(
                dict.fromkeys(
                    headings[k][0] + "".join(" (%s)" % x for x in headings[k][1:])
                    for k, c in enumerate(cells)
                    if c == cell and k < len(headings) and headings[k]
                )
            )
            pairs.append("%s: %s" % (" / ".join(over), cell[0]) if over else cell[0])
        rows.append(("[%s] " % group if group else "") + "; ".join(pairs))
        empty_group = False
    return rows + ([group] if empty_group else [])


def _table_passages(table, heading):
    """Passages of one table: the whole table when small, else one per body
    row (with caption and column headings) and the caption itself."""
    label = table.find("label")
    caption = table.find("caption")
    label = _plain_text(label) if label is not None else "Table"
    caption = _element_text(caption) if caption is not None else ""
    title = ("%s. %s" % (label, caption)).strip()[:400]
    foot = table.find("table-wrap-foot")
    foot = _element_text(foot)[:600] if foot is not None else ""
    # abbreviations the table defines ("PMA, postmenstrual age; ...")
    abbreviations = {
        a: e
        for a, e in _TABLE_ABBREVIATION.findall(foot)
        if a.upper() == a or len(a) <= 5
    }
    for br in table.iter("break"):  # line breaks inside a cell separate entries
        br.tail = "; " + (br.tail or "")
    bodies = list(table.iter("table")) or [table]
    rows = [r for body in bodies for r in _table_rows(body) if len(r) >= 3]

    def expansions(text):
        return " ".join(
            e
            for a, e in abbreviations.items()
            if re.search(r"(?<![A-Za-z])%s(?![A-Za-z])" % re.escape(a), text)
        )

    heading = heading or "Table"
    whole = title + " | " + " || ".join(rows) + ((" | " + foot) if foot else "")
    if rows and len(whole) <= TABLE_CHARS:
        return [("table", heading, whole, ("", ""), expansions(whole))]
    out = [
        ("table", heading, "%s | %s" % (title, row), (foot, ""), expansions(row))
        for row in rows
    ]
    if title:
        out.append(
            ("table", heading, title + ((" | " + foot) if foot else ""), ("", ""), "")
        )
    return out


def _article_passages(root):
    """Passages of one article: (kind, section, text, (before, after), extra
    scoring text). Tables are taken out of the tree first, so that paragraph
    text no longer contains them."""
    parent_of = {child: parent for parent in root.iter() for child in parent}
    section_of = {}

    def mark(el, heading):
        for child in el:
            h = heading
            if child.tag == "sec":
                title = child.find("title")
                h = _plain_text(title) if title is not None else heading
            section_of[child] = h
            mark(child, h)

    body = root.find(".//body")
    if body is not None:
        mark(body, None)
    tables = []
    for table in list(root.iter("table-wrap")):
        tables.append((table, section_of.get(table)))
        parent = parent_of.get(table)
        if parent is not None:
            try:
                parent.remove(table)
            except ValueError:
                pass
    out = []
    for heading, paragraph in _paragraphs(root):
        sentences = _sentences(paragraph)
        for i, sentence in enumerate(sentences):
            before = sentences[i - 1] if i else ""
            after = sentences[i + 1] if i + 1 < len(sentences) else ""
            out.append(("text", heading or "Body", sentence, (before, after), ""))
    for table, heading in tables:
        out += _table_passages(table, heading)
    return out


def _counts(terms):
    tf = {}
    for t in terms:
        tf[t] = tf.get(t, 0) + 1
    return tf


@register_tool("PMCFullTextSearchTool")
class PMCFullTextSearchTool(BaseTool):
    """Passages from the full text (text and tables) of open-access PubMed
    Central articles that answer a clinical question."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "ToolUniverse-PMC-fulltext-search"})

    def run(self, arguments=None):
        try:
            return self._run(arguments or {})
        except Exception as exc:  # never raise out of run()
            return {
                "status": "error",
                "error": "full-text search failed: %s: %s" % (type(exc).__name__, exc),
            }

    # -- requests -----------------------------------------------------------

    def _get(self, url, params=None, timeout=30, ncbi=True):
        """GET in the shared NCBI queue; two retries after a 429 or 5xx."""
        response = None
        api_key = get_credential("NCBI_API_KEY") if ncbi else None
        if api_key:
            params = dict(params or {}, api_key=api_key)
        for attempt in (0, 1, 2):
            if ncbi:
                wait_for_ncbi(api_key)
            response = self.session.get(url, params=params, timeout=timeout)
            if response.status_code in (429, 500, 502, 503) and attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            return response
        return response

    def _esearch(self, term, size):
        try:
            r = self._get(
                ESEARCH_URL,
                {
                    "db": "pmc",
                    "term": term,
                    "retmax": size,
                    "sort": "relevance",
                    "retmode": "json",
                    "tool": "ToolUniverse",
                },
                SEARCH_TIMEOUT,
            )
            r.raise_for_status()
            d = r.json().get("esearchresult") or {}
            return (
                int(d.get("count") or 0),
                ["PMC" + i for i in (d.get("idlist") or [])],
                None,
            )
        except Exception as exc:  # reported per search in "searched"
            return None, [], "search failed: %s" % type(exc).__name__

    def _summaries(self, pmcids):
        """{pmcid: title, journal, year, pmid} from PMC esummary (50 per request)."""
        rows = {}
        for k in range(0, len(pmcids), 50):
            chunk = [p.replace("PMC", "") for p in pmcids[k : k + 50]]
            try:
                s = self._get(
                    ESUMMARY_URL,
                    {
                        "db": "pmc",
                        "id": ",".join(chunk),
                        "retmode": "json",
                        "tool": "ToolUniverse",
                    },
                    SEARCH_TIMEOUT,
                )
                s.raise_for_status()
                result = s.json().get("result") or {}
            except Exception:  # ranking falls back to what is known
                continue
            for i in chunk:
                x = result.get(i) or {}
                pmid = next(
                    (
                        a.get("value")
                        for a in (x.get("articleids") or [])
                        if a.get("idtype") == "pmid"
                    ),
                    None,
                )
                rows["PMC" + i] = {
                    "title": x.get("title"),
                    "journal": x.get("fulljournalname") or x.get("source"),
                    "year": (x.get("pubdate") or x.get("epubdate") or "")[:4],
                    "pmid": pmid,
                }
        return rows

    def _abstracts(self, pmids):
        """{pmid: (title + abstract, publication types)} from PubMed (100 per request)."""
        out = {}
        pmids = [p for p in pmids if p]
        for k in range(0, len(pmids), 100):
            chunk = pmids[k : k + 100]
            try:
                r = self._get(
                    EFETCH_URL,
                    {
                        "db": "pubmed",
                        "id": ",".join(chunk),
                        "retmode": "xml",
                        "tool": "ToolUniverse",
                    },
                    SEARCH_TIMEOUT,
                )
                r.raise_for_status()
                root = ET.fromstring(r.content)
            except Exception:  # ranking falls back to titles
                continue
            for article in root.iter("PubmedArticle"):
                pmid = article.findtext(".//MedlineCitation/PMID")
                title = article.find(".//ArticleTitle")
                title = "".join(title.itertext()) if title is not None else ""
                abstract = " ".join(
                    "".join(x.itertext()) for x in article.iter("AbstractText")
                )
                types = [t.text or "" for t in article.iter("PublicationType")]
                out[pmid] = (title + " " + abstract, types)
        return out

    def _fetch(self, pmcid):
        """(pmcid, JATS root or None, reason): NCBI PMC efetch, then Europe PMC
        fullTextXML with a short timeout (an article not served in time is
        skipped and reported)."""
        reasons = []
        number = pmcid.upper().replace("PMC", "")
        for name, url, params, timeout in (
            (
                "ncbi",
                EFETCH_URL,
                {"db": "pmc", "id": number, "rettype": "xml"},
                NCBI_FETCH_TIMEOUT,
            ),
            (
                "europepmc",
                EUROPEPMC_FULLTEXT_URL % pmcid,
                None,
                EUROPEPMC_FETCH_TIMEOUT,
            ),
        ):
            try:
                r = self._get(url, params, timeout, ncbi=(name == "ncbi"))
                if r.status_code == 200 and b"<body" in r.content:
                    return pmcid, ET.fromstring(r.content), None
                reasons.append(
                    "%s HTTP %s%s"
                    % (
                        name,
                        r.status_code,
                        "" if r.status_code != 200 else " without body",
                    )
                )
            except Exception as exc:  # the next source is tried
                reasons.append("%s %s" % (name, type(exc).__name__))
        return pmcid, None, "full text not available (%s)" % "; ".join(reasons)

    # -- search -------------------------------------------------------------

    def _search_plan(self, medicine, topic, aspect):
        """The searches for one medicine (or none), most precise first."""
        med = [_medicine_clause(medicine[1], "tiab")] if medicine else []
        populations = [w for w in topic if set(clinical_terms(w)) & POPULATION_STEMS]
        if med and populations:
            # the patient group must be in title/abstract; the other topic words
            # are tried with it, then left to the ranking (several of them
            # together match almost nothing)
            pop = [_topic_clause(w, "tiab") for w in populations[:2]]
            rest = [w for w in topic if w not in populations][:4]
            rest_tiab = [_topic_clause(w, "tiab") for w in rest]
            rest_any = [_topic_clause(w, None) for w in rest]
            asp = [
                _topic_clause(w, None)
                for w in aspect
                if w.replace("-", "") not in CLASS_WORDS
            ][:2]
            return [
                med + pop + rest_tiab,
                med + pop + rest_any,
                med + pop + asp,
                med + pop + [FILTER_REVIEW],
                med + pop,
            ]
        tiab = [_topic_clause(w, "tiab") for w in topic[:5]]
        anywhere = [_topic_clause(w, None) for w in topic[:5]]
        any_tiab = ["(%s)" % " OR ".join(tiab)] if len(tiab) > 1 else tiab
        if med and not tiab:
            return [
                med + [_topic_clause(w, None) for w in aspect[:2]],
                med,
                med + [FILTER_REVIEW],
            ]
        if med:
            return [
                med + tiab,
                med + anywhere,
                med + any_tiab,
                med + anywhere + [FILTER_REVIEW],
            ]
        searches = [
            tiab,
            anywhere,
            tiab[:2]
            + (["(%s)" % " OR ".join(tiab[2:])] if len(tiab) > 3 else tiab[2:3]),
            anywhere + [FILTER_REVIEW],
        ]
        if len(tiab) >= 4:
            searches.append(tiab[:3])
        return searches

    def _candidates(self, medicine, topic, aspect, searched, deadline):
        """Candidate PMCIDs for one medicine, in search order, each search
        reported in ``searched``."""
        found, terms_seen = [], set()
        for clauses in self._search_plan(medicine, topic, aspect):
            if not clauses or time.time() > deadline:
                continue
            term = " AND ".join(clauses + [FILTER_OPEN_ACCESS])
            if term in terms_seen:
                continue
            terms_seen.add(term)
            count, ids, err = self._esearch(term, POOL_PER_SEARCH)
            searched.append(
                {"search": term, "articles_found": count}
                if err is None
                else {"search": term, "error": err}
            )
            for i in ids:
                if i not in found:
                    found.append(i)
        return found

    def _article_order(self, focus, pools, topic_terms, aspect_terms):
        """PMCIDs in reading order: each medicine's candidates ranked by BM25
        of the query words over PubMed title (counted twice) and abstract,
        medicines taking turns."""
        all_ids = list(dict.fromkeys(i for pool in pools for i in pool))
        meta = self._summaries(all_ids)
        abstracts = self._abstracts([(meta.get(i) or {}).get("pmid") for i in all_ids])
        population = topic_terms & POPULATION_STEMS
        texts = {}
        for i in all_ids:
            m = meta.get(i) or {}
            abstract = abstracts.get(m.get("pmid"))
            title = m.get("title") or ""
            texts[i] = (
                clinical_terms(
                    title + " " + title + " " + (abstract[0] if abstract else "")
                ),
                abstract[1] if abstract else [],
            )
        n_docs = max(len(texts), 1)
        average = sum(len(v[0]) for v in texts.values()) / n_docs or 1.0
        doc_freq = {}

        def frequency(term):
            if term not in doc_freq:
                doc_freq[term] = sum(1 for v in texts.values() if term in v[0])
            return doc_freq[term]

        def score(pmcid, medicine):
            terms, types = texts[pmcid]
            present = set(terms)
            if medicine and not any(
                set(clinical_terms(n)) <= present for n in medicine[1]
            ):
                return -1.0
            tf = _counts(terms)
            s = 0.0
            for t in topic_terms | aspect_terms:
                f = tf.get(t, 0)
                if f:
                    df = frequency(t)
                    weight = math.log(1 + (n_docs - df + 0.5) / (df + 0.5)) * (
                        1.5 if t in topic_terms else 1.0
                    )
                    s += (
                        weight
                        * f
                        * 2.2
                        / (f + 1.2 * (0.25 + 0.75 * len(terms) / average))
                    )
            if topic_terms and not (topic_terms & present):
                s *= 0.3
            if population and not (population & present):
                s *= 0.2  # not about the patient group the query names
            if any(x in REVIEW_TYPES for x in types):
                s *= 1.3
            return s

        ranked = [
            sorted(pool, key=lambda p, m=focus[k]: -score(p, m))
            for k, pool in enumerate(pools)
        ]
        order, k = [], 0
        while any(k < len(r) for r in ranked):
            for r in ranked:
                if k < len(r) and r[k] not in order:
                    order.append(r[k])
            k += 1
        return order, meta

    # -- the call -----------------------------------------------------------

    def _run(self, arguments):
        t0 = time.time()
        query = arguments.get("query")
        if not (isinstance(query, str) and query.strip()):
            return {
                "status": "error",
                "error": "query is required, e.g. query='vancomycin preterm neonate dosing interval'.",
            }
        query = query.strip()
        try:
            n_articles = int(arguments.get("max_articles") or DEFAULT_ARTICLES)
        except (TypeError, ValueError):
            n_articles = DEFAULT_ARTICLES
        medicines, topic, aspect = parse_clinical_query(query)
        if len(medicines) > 1:
            # at least three articles per medicine; the passages stay capped
            n_articles = max(
                n_articles if arguments.get("max_articles") else 0,
                3 * min(len(medicines), MAX_MEDICINES),
            )
        n_articles = max(1, min(MAX_ARTICLES, n_articles))
        if not medicines and not topic and not aspect:
            return {
                "status": "error",
                "error": "query has no content words to search for.",
            }
        if not topic and not medicines:
            topic, aspect = aspect, []
        searched = []
        focus = medicines[:MAX_MEDICINES] or [None]
        deadline = t0 + SEARCH_SECONDS
        pools = [self._candidates(m, topic, aspect, searched, deadline) for m in focus]
        if not any(pools):
            failed = any(s.get("error") for s in searched)
            return {
                "status": "error" if failed else "no_match",
                **({"error": "PubMed Central did not answer."} if failed else {}),
                "query": query,
                "searched": searched,
                "passages": [],
                "note": (
                    "PubMed Central did not answer; try again."
                    if failed
                    else "No open-access article in PubMed Central matches. Use fewer words: one "
                    "medicine, the patient group and what you need (e.g. 'vancomycin neonates dosing')."
                ),
            }
        topic_terms = set(t for w in topic for t in clinical_terms(w.replace("-", " ")))
        aspect_terms = set(
            t for w in aspect for t in clinical_terms(w.replace("-", " "))
        )
        order, meta = self._article_order(focus, pools, topic_terms, aspect_terms)

        articles, units, skipped = [], [], []
        for pmcid in order:
            if len(articles) >= n_articles or time.time() - t0 > BUDGET_SECONDS:
                break
            _pmcid, root, err = self._fetch(pmcid)
            if root is None:
                skipped.append({"pmcid": pmcid, "reason": err})
                continue
            article_meta = _article_meta(root)
            article_el = root if root.tag == "article" else root.find(".//article")
            info = meta.get(pmcid) or {}
            article = {
                "pmcid": pmcid,
                "title": article_meta["title"] or info.get("title"),
                "journal": article_meta["journal"] or info.get("journal"),
                "year": info.get("year"),
                "type": article_el.get("article-type")
                if article_el is not None
                else None,
            }
            index = len(articles)
            articles.append(article)
            units.append(
                (index, "title", "Title", article["title"] or "", ("", ""), "")
            )
            units += [(index,) + unit for unit in _article_passages(root)]
        if not units:
            note = "None of the matching articles' full text could be fetched."
            reply = {
                "status": "no_match",
                "query": query,
                "searched": searched,
                "articles_skipped": skipped,
                "passages": [],
                "note": note,
            }
            if any(_SERVICE_FAILURE.search(x["reason"]) for x in skipped):
                reply.update(status="error", error=note + " Try again later.")
            return reply
        passages, named_medicine = self._rank_passages(
            query, focus, topic, aspect, topic_terms, articles, units
        )
        out = {
            "query": query,
            "medicines_searched": [m[0] for m in focus if m],
            "topic_words": topic,
            "aspect_words": aspect,
            "searched": searched,
            "articles_read": [
                {k: a[k] for k in ("pmcid", "title", "journal", "year", "type")}
                for a in articles
            ],
            "passages": passages,
            "seconds": round(time.time() - t0, 1),
        }
        if skipped:
            out["articles_skipped"] = skipped
        if not passages:
            out.update(
                status="no_match",
                note="The %d article(s) read have no passage with the query words%s. Try other "
                "words for the patient group or the question."
                % (len(articles), " and the medicine" if named_medicine else ""),
            )
        else:
            out.update(
                status="success",
                note="Passages (sentences with their neighbours, and table rows written as "
                "'column heading: cell') from the full text of open-access articles, best first. "
                "Each names its article (PMCID, title, year, type: review, research or "
                "guideline); check the population and setting before relying on it. Several "
                "medicines in one query are searched separately and take turns in the list.",
            )
        remarks = []
        failures = sum(1 for s in searched if s.get("error"))
        if failures:
            remarks.append(
                "%d of %d searches failed (see searched), so articles may be missing."
                % (failures, len(searched))
            )
        if len(articles) < min(n_articles, len(order)) and not skipped:
            remarks.append(
                "Reading stopped after %d articles because time ran out."
                % len(articles)
            )
        if not any(focus):
            remarks.append(
                "No medicine name was recognised in the query, so passages were not "
                "restricted to one: check which medicine each is about."
            )
        if remarks:
            out["note"] += " " + " ".join(remarks)
        return out

    def _rank_passages(self, query, focus, topic, aspect, topic_terms, articles, units):
        """(passages, whether a medicine was named): BM25 over all passages read."""
        query_words = list(topic + aspect)
        for m in focus:
            if m:
                query_words += m[1]
        query_terms = list(
            dict.fromkeys(
                t for w in query_words for t in clinical_terms(w.replace("-", " "))
            )
        )
        docs = [clinical_terms(u[3] + " " + u[5]) for u in units]
        n = len(docs)
        average = sum(len(d) for d in docs) / max(n, 1)
        doc_sets = [set(d) for d in docs]
        df = {t: sum(1 for d in doc_sets if t in d) for t in query_terms}
        idf = {t: math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in query_terms}
        for t in topic_terms & set(idf):  # the patient group / condition weigh more
            idf[t] *= 1.5
        medicine_terms = [
            set(t for name in m[1] for t in clinical_terms(name)) for m in focus if m
        ]
        title_terms = [set(clinical_terms(a["title"] or "")) for a in articles]
        population = topic_terms & POPULATION_STEMS
        dose_question = bool(set(aspect) & DOSE_ASPECT_WORDS) or bool(
            DOSE_PATTERN.search(query)
        )
        need = 2 if len(query_terms) >= 3 else 1
        scored = []
        for ui, (unit, doc) in enumerate(zip(units, docs)):
            ai, kind, section, text, context, _extra = unit
            if kind == "title":
                continue
            tf = _counts(doc)
            context_terms = (
                set(clinical_terms(" ".join(context))) if kind == "text" else set()
            )
            b = BM25_B if kind == "text" else TABLE_BM25_B
            s = 0.0
            for t in query_terms:
                f = tf.get(t, 0)
                if f:
                    s += (
                        idf[t]
                        * f
                        * (BM25_K1 + 1)
                        / (f + BM25_K1 * (1 - b + b * len(doc) / average))
                    )
                elif t in context_terms:
                    s += 0.3 * idf[t]  # a query word in the neighbouring sentences
            if s <= 0:
                continue
            present = doc_sets[ui] | context_terms
            medicine_index = None
            if medicine_terms:
                hits = [k for k, mt in enumerate(medicine_terms) if mt & present]
                if not hits:
                    continue
                medicine_index = hits[0]
            matched = [t for t in query_terms if t in present]
            if len(matched) < need:
                continue
            if population and not (population & (present | title_terms[ai])):
                continue  # not about the patient group the query names
            if topic_terms:
                cover = len(topic_terms & present) / len(topic_terms)
                title_cover = len(topic_terms & title_terms[ai]) / len(topic_terms)
                if not cover and not title_cover:
                    continue
                s *= 0.6 + 0.8 * max(cover, 0.5 * title_cover)
            if population and has_population_sign(population, text):
                s *= 1.3  # the passage itself is about the patient group
            if dose_question and DOSE_PATTERN.search(text):
                s *= 1.5
            if kind == "text" and section and _METHODS_HEADING.search(section):
                s *= 0.7
            scored.append((s, ui, medicine_index, matched))
        scored.sort(key=lambda x: -x[0])
        return self._select(scored, units, doc_sets, articles, focus), bool(
            medicine_terms
        )

    @staticmethod
    def _select(scored, units, doc_sets, articles, focus):
        """Best passages, medicines taking turns; at most PER_ARTICLE per article
        and no near-duplicates."""
        queues = {}
        for item in scored:
            queues.setdefault(item[2], []).append(item)
        passages, per_article, kept = [], {}, []
        while len(passages) < MAX_PASSAGES and any(queues.values()):
            for queue in queues.values():
                while queue:
                    _s, ui, medicine_index, matched = queue.pop(0)
                    ai, kind, section, text, context, _extra = units[ui]
                    if per_article.get(ai, 0) >= PER_ARTICLE:
                        continue
                    terms = doc_sets[ui]
                    if any(len(terms & k) >= 0.8 * len(terms | k) for k in kept):
                        continue
                    per_article[ai] = per_article.get(ai, 0) + 1
                    kept.append(terms)
                    passages.append(
                        _passage(
                            len(passages) + 1,
                            articles[ai],
                            kind,
                            section,
                            text,
                            context,
                        )
                    )
                    if medicine_index is not None:
                        passages[-1]["medicine"] = focus[medicine_index][0]
                    passages[-1]["matched_terms"] = matched
                    break
                if len(passages) >= MAX_PASSAGES:
                    break
        return passages


def _cut(text):
    return text[:CONTEXT_CHARS] + (" ..." if len(text) > CONTEXT_CHARS else "")


def _passage(rank, article, kind, section, text, context):
    limit = TABLE_CHARS if kind == "table" else TEXT_CHARS
    p = {
        "rank": rank,
        "pmcid": article["pmcid"],
        "article": article["title"],
        "year": article["year"],
        "article_type": article["type"],
        "section": section,
        "kind": kind,
        "text": text[:limit] + (" ..." if len(text) > limit else ""),
    }
    if kind == "text":
        if context[0]:
            cut = "... " if len(context[0]) > CONTEXT_CHARS else ""
            p["before"] = cut + context[0][-CONTEXT_CHARS:]
        if context[1]:
            p["after"] = _cut(context[1])
    elif context[0]:
        p["table_note"] = _cut(context[0])
    return p
