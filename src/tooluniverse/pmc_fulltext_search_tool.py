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
  * searches PubMed Central (open-access subset) for the named medicines
    (at most MAX_MEDICINES), all of them together, with the topic words, first in
    title/abstract, then relaxing step by step (topic words anywhere, fewer
    topic words, review/guideline articles only); without a medicine, the topic
    words alone. Only when fewer than ENOUGH_TOGETHER passages name all the
    medicines, each is searched separately as well, and the answer says so;
  * ranks each medicine's candidates by BM25 of the query words over their
    PubMed title and abstract (an article not about a named patient group is
    ranked down; reviews and guidelines are raised), medicines taking turns;
  * reads the full text (JATS XML; NCBI efetch, then Europe PMC) of up to
    ``max_articles`` articles within a time budget and splits it into
    sentences (with their neighbours) and tables, both read by jats_text.
    A table is given as printed: whole when it is small, otherwise the rows
    found, with the heading rows, every row above them that holds no value,
    and "[…]" where rows are left out. No heading is ever assigned to a value:
    which one it belongs to is not certain from the XML. Only the ranking looks
    at headings, and counts abbreviations as what the footnotes say they mean;
  * ranks all passages together with BM25 over canonical word stems; a
    passage must name a searched medicine when the query names one, and be
    about the patient group the query names (the passage, its neighbours or
    its article title); a passage holding a dose is preferred for a dosing
    question; passages that name all the medicines come first; at most PER_ARTICLE
    passages per article, MAX_PASSAGES in all, single medicines taking turns.

NCBI's request rate is shared with every other NCBI tool of the process. No
article, drug or condition is named in this code.
"""

import math
import re
import time
import xml.etree.ElementTree as ET
from typing import NamedTuple, Optional, Tuple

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
from .jats_text import (
    Table,
    article_passages,
    cut,
    element_text,
    rows_above,
    table_lines,
    table_notes,
)
from .ncbi_eutils_tool import wait_for_ncbi
from .tool_registry import register_tool

ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
EUROPEPMC_FULLTEXT_URL = (
    "https://www.ebi.ac.uk/europepmc/webservices/rest/%s/fullTextXML"
)
FILTER_OPEN_ACCESS = '"open access"[filter]'
# NCBI's `pmc` database has no publication-type field (einfo lists 45 fields
# for db=pmc and PT is not one of them), so esearch rewrites `review[pt]` to
# `"review"[All Fields]` without saying so: the [pt] form of this clause
# matched 8,225,917 PMC records -- nearly the whole archive -- and narrowed
# "vancomycin[tiab] AND neonate[tiab]" from 66 hits to 52, i.e. it kept every
# article that merely says "review" somewhere in its text. Restricting on the
# title field, which db=pmc does index, is a restriction that holds: 520,762
# records, and 5 of those same 66.
FILTER_REVIEW = (
    '(review[ti] OR guideline[ti] OR "practice guideline"[ti] OR '
    '"systematic review"[ti] OR meta-analysis[ti] OR consensus[ti])'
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
ENOUGH_TOGETHER = 5  # passages that name all medicines; below, search each one too
TEXT_CHARS = 700
TABLE_CHARS = 2000  # a table up to this size is one passage
LINE_CHARS = 400  # of a table's caption, and of a row above the row found
FOOT_CHARS = 600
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
# The query is about medicines given together, not about each of them.
_COMBINED = re.compile(r"\b(interact|combin|concomitant|together|co-?admin)", re.I)
# A column heading with the unit of a dose: "Dose (mg/kg/dose)".
_UNIT_HEADING = re.compile(
    r"\bdos\w+[^:|]{0,20}\((?:[mµμ]|mc)?(?:g|mol|iu|units?)\b[^)]*\)", re.I
)
# Sections of an article that describe how it was made, not what it found.
_METHODS_HEADING = re.compile(
    r"\b(method|search strateg|literature search|evidence acquisition|data (?:source|extraction|"
    r"collection)|study selection|eligibility|inclusion|exclusion|statistical analys|"
    r"risk of bias|quality assessment|keyword|abbreviation|funding|conflict|author|"
    r"acknowledg|disclosure|supplementary)",
    re.I,
)
# Behind the end of a sentence and its reference numbers; not behind an initial.
_SENTENCE_END = re.compile(r"(?<!\b[A-Z])([.!?;](?: \[[\d ,;–-]+\])*)\s+(?=[A-Z(\[])")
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
    parts = _SENTENCE_END.sub(r"\1\n", text).split("\n")
    return [part.strip() for part in parts if len(part.strip()) > 2]


class _Unit(NamedTuple):
    """What is ranked: a sentence, a small table, or a row of a larger one."""

    article: int
    kind: str  # "title", "text" or "table"
    section: str
    text: str  # a sentence; of a table, what the ranking looks at
    context: Tuple[str, str] = ("", "")  # the sentences before and after
    extra: str = ""  # abbreviations of the text, written out
    table: Optional[Table] = None
    row: Optional[int] = None  # None: the whole table


def _article_meta(root):
    def first(path):
        el = root.find(path)
        return element_text(el) if el is not None else None

    return {
        "title": first(".//article-meta//article-title"),
        "journal": first(".//journal-title"),
    }


def _article_units(article, index):
    """The units of one article. Sentences of methods-type sections, headings and
    keyword lists are left out; tables are read wherever they stand."""
    units = []
    passages = article_passages(article, everything=True)
    for place, passage in enumerate(passages):
        section = passage.path[-1] if passage.path else ""
        table = passage.table
        if table is not None:
            if place == 0 or passages[place - 1].table is not table:
                units += _table_units(table, index, section or "Table")
            continue
        if passage.path[:1] == ("Abstract",):
            section = "Abstract"
        elif any(_METHODS_HEADING.search(title) for title in passage.path):
            continue
        if passage.heading or re.match(
            r"(?i)\s*(key ?words?|abbreviations?)\s*:", passage.text
        ):
            continue
        sentences = _sentences(passage.text)
        if passage.intro:  # a list item: "we advise:"
            sentences.insert(0, _sentences(passages[passage.intro[-1]].text)[-1])
        for i, sentence in enumerate(sentences):
            if i == 0 and passage.intro:
                continue
            before = sentences[i - 1] if i else ""
            after = sentences[i + 1] if i + 1 < len(sentences) else ""
            units.append(
                _Unit(index, "text", section or "Body", sentence, (before, after))
            )
    return units


def _table_units(table, index, section):
    notes = " ".join(note for _mark, note in table.notes)
    abbreviations = {
        a: e
        for a, e in _TABLE_ABBREVIATION.findall(notes)
        if a.upper() == a or len(a) <= 5
    }

    def unit(text, row):
        extra = " ".join(
            e
            for a, e in abbreviations.items()
            if re.search(r"(?<![A-Za-z])%s(?![A-Za-z])" % re.escape(a), text)
        )
        return _Unit(index, "table", section, text, ("", ""), extra, table, row)

    whole = "\n".join(table_lines(table))
    if len(whole) <= TABLE_CHARS or not table.rows:
        return [unit(whole, None)]
    head = "\n".join(table.head)
    return [
        unit("\n".join([head, *(table.rows[k].text for k in row.context), row.text]), n)
        for n, row in enumerate(table.rows)
    ]


def _table_answer(table, found):
    """(text, footnotes) of a table: whole, or with the rows ``found``, the
    heading rows and every row above that holds no value, as printed."""
    if found is None:
        lines = [cut(line, TABLE_CHARS) for line in table_lines(table)]
    else:
        beside = {table.rows[k].block for k in found}
        shown = set(found).union(*(rows_above(table, k) for k in found))
        company = {k for k, row in enumerate(table.rows) if row.block in beside}
        company |= {k + 1 for k in found} | {k - 1 for k in found}
        company &= set(range(len(table.rows)))
        more = shown.union(company, *(rows_above(table, k) for k in company))
        if len("\n".join(table_lines(table, more))) <= TABLE_CHARS:
            shown = more
        short = table._replace(
            head=[
                cut(x, TABLE_CHARS if " | " in x else LINE_CHARS) for x in table.head
            ],
            rows=[
                row._replace(
                    text=cut(row.text, TABLE_CHARS if k in found else LINE_CHARS)
                )
                for k, row in enumerate(table.rows)
            ],
        )
        lines = table_lines(short, shown)
    return "\n".join(lines), cut("\n".join(table_notes(table, lines)), FOOT_CHARS)


def _counts(terms):
    tf = {}
    for t in terms:
        tf[t] = tf.get(t, 0) + 1
    return tf


def _names(medicine, terms):
    """Whether one of the medicine's names is, as a whole, among the terms."""
    return any(set(clinical_terms(name)) <= terms for name in medicine[1])


def _asks_dose(query, aspect):
    return bool(set(aspect) & DOSE_ASPECT_WORDS or DOSE_PATTERN.search(query))


def _term_reader(medicines):
    """clinical_terms, with the other names of a medicine read as its generic name
    ("rifampin" as "rifampicin"), so that they do not count as two query words."""
    generic = {}
    for _name, names in medicines:
        *others, last = [clinical_terms(name) for name in names]
        if len(last) == 1:
            generic.update({t[0]: last[0] for t in others if len(t) == 1})
    return lambda text: [generic.get(t, t) for t in clinical_terms(text)]


class _NCBIError(Exception):
    """NCBI answered with HTTP 200 and an error in the text."""


def _ncbi_result(answer, key):
    """The part ``key`` of an NCBI JSON answer; an error in it is raised."""
    result = answer.get(key) if isinstance(answer, dict) else None
    said = (result or {}).get("ERROR") or (
        answer.get("error") or answer.get("ERROR") if isinstance(answer, dict) else None
    )
    if said or not isinstance(result, dict):
        raise _NCBIError(str(said or "no result")[:200])
    return result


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
            d = _ncbi_result(r.json(), "esearchresult")
            if "count" not in d:
                raise _NCBIError("an answer without a count")
            return (
                int(d.get("count") or 0),
                ["PMC" + i for i in (d.get("idlist") or [])],
                None,
            )
        except _NCBIError as exc:
            return None, [], "search failed: NCBI answered: %s" % exc
        except Exception as exc:  # reported per search in "searched"
            return None, [], "search failed: %s" % type(exc).__name__

    def _summaries(self, pmcids, failed):
        """{pmcid: title, journal, year, pmid} from PMC esummary (50 per request);
        a request that failed is added to ``failed``."""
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
                result = _ncbi_result(s.json(), "result")
            except Exception as exc:  # ranking falls back to what is known
                failed.append(type(exc).__name__)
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

    def _abstracts(self, pmids, failed):
        """{pmid: (title + abstract, publication types)} from PubMed (100 per
        request); a request that failed is added to ``failed``."""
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
                if root.find(".//ERROR") is not None or root.tag == "ERROR":
                    raise _NCBIError("no abstracts")
            except Exception as exc:  # ranking falls back to titles
                failed.append(type(exc).__name__)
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
                said = re.search(rb"<ERROR>(.*?)</ERROR>", r.content, re.S)
                if r.status_code == 200 and said:
                    said = said[1].decode("utf-8", "replace").strip()
                    reasons.append("%s Error: %s" % (name, said[:200]))
                    continue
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

    def _search_plan(self, medicines, topic, aspect):
        """The searches for articles on all the ``medicines`` (or none), most
        precise first."""
        med = [_medicine_clause(m[1], "tiab") for m in medicines]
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

    def _candidates(self, medicines, topic, aspect, searched, deadline):
        """Candidate PMCIDs for all the ``medicines``, in search order, each
        search reported in ``searched``."""
        found, terms_seen = [], set()
        plan = self._search_plan(medicines, topic, aspect)
        if len(medicines) > 1:  # few abstracts may name them all
            plan.append([_medicine_clause(m[1], None) for m in medicines])
        for clauses in plan:
            if (
                clauses is plan[-1]
                and len(medicines) > 1
                and len(found) >= MAX_ARTICLES
            ):
                continue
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

    def _article_order(self, groups, pools, topic_terms, aspect_terms, failed):
        """PMCIDs in reading order: the candidates of each group of medicines
        ranked by BM25 of the query words over PubMed title (counted twice) and
        abstract, groups taking turns."""
        read = _term_reader([m for group in groups for m in group])
        all_ids = list(dict.fromkeys(i for pool in pools for i in pool))
        meta = self._summaries(all_ids, failed)
        abstracts = self._abstracts(
            [(meta.get(i) or {}).get("pmid") for i in all_ids], failed
        )
        population = topic_terms & POPULATION_STEMS
        texts = {}
        for i in all_ids:
            m = meta.get(i) or {}
            abstract = abstracts.get(m.get("pmid"))
            title = m.get("title") or ""
            texts[i] = (
                read(title + " " + title + " " + (abstract[0] if abstract else "")),
                abstract[1] if abstract else [],
            )
        n_docs = max(len(texts), 1)
        average = sum(len(v[0]) for v in texts.values()) / n_docs or 1.0
        doc_freq = {}

        def frequency(term):
            if term not in doc_freq:
                doc_freq[term] = sum(1 for v in texts.values() if term in v[0])
            return doc_freq[term]

        def score(pmcid, medicines):
            terms, types = texts[pmcid]
            present = set(terms)
            missing = sum(not _names(m, present) for m in medicines)
            if missing and len(medicines) == 1:
                return -1.0
            wanted = topic_terms
            if len(medicines) > 1:
                wanted = topic_terms.union(*(read(m[1][-1]) for m in medicines))
            tf = _counts(terms)
            s = 0.0
            for t in wanted | aspect_terms:
                f = tf.get(t, 0)
                if f:
                    df = frequency(t)
                    weight = math.log(1 + (n_docs - df + 0.5) / (df + 0.5)) * (
                        1.5 if t in wanted else 1.0
                    )
                    s += (
                        weight
                        * f
                        * 2.2
                        / (f + 1.2 * (0.25 + 0.75 * len(terms) / average))
                    )
            s *= 0.3**missing
            if topic_terms and not (topic_terms & present):
                s *= 0.3
            if population and not (population & present):
                s *= 0.2  # not about the patient group the query names
            if any(x in REVIEW_TYPES for x in types):
                s *= 1.3
            return s

        ranked = [
            sorted(pool, key=lambda p, m=groups[k]: -score(p, m))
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
        focus = medicines[:MAX_MEDICINES]
        groups = [focus]  # all medicines in one article first
        deadline = t0 + SEARCH_SECONDS
        pools = [self._candidates(focus, topic, aspect, searched, deadline)]
        apart = len(focus) > 1 and not pools[0]
        if apart:
            groups = [[m] for m in focus]
            pools = [
                self._candidates(g, topic, aspect, searched, deadline) for g in groups
            ]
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
        unranked = []  # requests for titles and abstracts that failed
        articles, units, skipped, order = [], [], [], []

        def read(groups, pools, limit):
            """Fetch the best articles of the pools until ``limit`` are read."""
            found, meta = self._article_order(
                groups, pools, topic_terms, aspect_terms, unranked
            )
            found = [pmcid for pmcid in found if pmcid not in order]
            order.extend(found)
            for pmcid in found:
                if len(articles) >= limit or time.time() - t0 > BUDGET_SECONDS:
                    break
                _pmcid, root, err = self._fetch(pmcid)
                if root is None:
                    skipped.append({"pmcid": pmcid, "reason": err})
                    continue
                article_meta = _article_meta(root)
                article_el = root if root.tag == "article" else root.find(".//article")
                info = meta.get(pmcid) or {}
                index = len(articles)
                articles.append(
                    {
                        "pmcid": pmcid,
                        "title": article_meta["title"] or info.get("title"),
                        "journal": article_meta["journal"] or info.get("journal"),
                        "year": info.get("year"),
                        "type": article_el.get("article-type")
                        if article_el is not None
                        else None,
                    }
                )
                title = articles[-1]["title"] or ""
                units.append(_Unit(index, "title", "Title", title))
                if article_el is not None:
                    units.extend(_article_units(article_el, index))

        def rank():
            return self._rank_passages(
                query, focus, topic, aspect, topic_terms, articles, units
            )

        read(groups, pools, n_articles)
        passages, n_together, n_matching, n_shown = rank()
        if len(focus) > 1 and not apart and n_together < ENOUGH_TOGETHER:
            apart, groups = True, [[m] for m in focus]
            deadline = max(deadline, time.time() + SEARCH_SECONDS / 2)
            pools = [
                self._candidates(g, topic, aspect, searched, deadline) for g in groups
            ]
            n_articles = MAX_ARTICLES
            read(groups, pools, n_articles)
            passages, n_together, n_matching, n_shown = rank()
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
        out = {
            "query": query,
            "medicines_searched": [m[0] for m in focus],
            "topic_words": topic,
            "aspect_words": aspect,
            "searched": searched,
            "articles_read": [
                {k: a[k] for k in ("pmcid", "title", "journal", "year", "type")}
                for a in articles
            ],
            "passages": passages,
            "passages_matching": n_matching,
            "seconds": round(time.time() - t0, 1),
        }
        if skipped:
            out["articles_skipped"] = skipped
        if not passages:
            out.update(
                status="no_match",
                note="The %d article(s) read have no passage with the query words%s (the text of "
                "methods sections was not searched). Try other words for the patient group or the "
                "question." % (len(articles), " and the medicine" if focus else ""),
            )
        else:
            out.update(
                status="success",
                note="Passages (sentences with their neighbours, and tables) from the full text of "
                "open-access articles, best first. Tables are as printed: one line for a row, cells "
                "separated by |, a merged cell repeated in every row and column it covers, '[…]' "
                "where something is left out. Read each value against the heading rows and the lines "
                "above it; which of them it belongs to is not stated by this tool. The text of "
                "methods sections was not searched (their tables were). "
                "Each names its article (PMCID, title, year, type: review, research or "
                "guideline); check the population and setting before relying on it.",
            )
        remarks = []
        if apart:
            remarks.append(
                "Passages here that name %s together%s: %d. So each medicine was also searched "
                "separately; 'medicine' says which one a passage is about."
                % (
                    " and ".join(m[0] for m in focus),
                    " with a dose"
                    if _asks_dose(query, aspect) and not _COMBINED.search(query)
                    else "",
                    n_together,
                )
            )
        elif len(focus) > 1:
            remarks.append(
                "Articles on %s together were searched, and passages that name them all come "
                "first." % " and ".join(m[0] for m in focus)
            )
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
        if n_matching > n_shown:
            remarks.append(
                "%d more sentences or table rows of these articles also match (at most %d passages "
                "are shown, %d of one article); ask a narrower question, or read an article by its "
                "PMCID." % (n_matching - n_shown, MAX_PASSAGES, PER_ARTICLE)
            )
        unread = len(order) - len(articles) - len(skipped)
        if unread > 0:
            remarks.append(
                "%d more articles were found and not read (max_articles)." % unread
            )
        if any(_SERVICE_FAILURE.search(x["reason"]) for x in skipped):
            remarks.append(
                "Some articles could not be fetched because a service failed (see "
                "articles_skipped)."
            )
        if unranked:
            remarks.append(
                "Titles or abstracts could not be fetched, so the choice of articles is less exact."
            )
        if not focus:
            remarks.append(
                "No medicine name was recognised in the query, so passages were not "
                "restricted to one: check which medicine each is about."
            )
        if remarks:
            out["note"] += " " + " ".join(remarks)
        return out

    def _rank_passages(self, query, focus, topic, aspect, topic_terms, articles, units):
        """(passages, how many of them name all of several medicines, number of
        matching units, number of them shown): BM25 over all units read."""
        read = _term_reader(focus)
        query_words = list(topic + aspect)
        for m in focus:
            query_words += m[1]
        query_terms = list(
            dict.fromkeys(t for w in query_words for t in read(w.replace("-", " ")))
        )
        docs = [read(u.text + " " + u.extra) for u in units]
        n = len(docs)
        average = sum(len(d) for d in docs) / max(n, 1)
        doc_sets = [set(d) for d in docs]
        df = {t: sum(1 for d in doc_sets if t in d) for t in query_terms}
        idf = {t: math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in query_terms}
        for t in topic_terms & set(idf):  # the patient group / condition weigh more
            idf[t] *= 1.5
        medicine_terms = [{t for name in m[1] for t in read(name)} for m in focus]
        title_terms = [set(read(a["title"] or "")) for a in articles]
        population = topic_terms & POPULATION_STEMS
        dose_question = _asks_dose(query, aspect)
        dose_each = dose_question and not _COMBINED.search(query)
        need = 2 if len(query_terms) >= 3 else 1
        scored = []
        for ui, (unit, doc) in enumerate(zip(units, docs)):
            ai, kind, _section, text, context = unit[:5]
            if kind == "title":
                continue
            tf = _counts(doc)
            context_terms = set(read(" ".join(context))) if kind == "text" else set()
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
            named, together = (), 0
            if medicine_terms:
                hits = [k for k, mt in enumerate(medicine_terms) if mt & present]
                if not hits:
                    continue
                named = tuple(focus[k][0] for k in hits)
            holds_dose = DOSE_PATTERN.search(text) or (
                kind == "table" and _UNIT_HEADING.search(text)
            )
            # All medicines named: 2 in the passage itself, 1 around it. A mere list
            # of names does not answer a question for doses.
            if len(focus) > 1 and (holds_dose or not dose_each):
                own = doc_sets[ui]
                if all(_names(m, own) for m in focus):
                    together = 2
                elif any(_names(m, own) for m in focus) and any(
                    all(_names(m, terms) for m in focus)
                    for terms in (present, title_terms[ai])
                ):
                    together, named = 1, tuple(m[0] for m in focus)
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
            if dose_question and holds_dose:
                s *= 1.5
            scored.append((s, ui, named, matched, together))
        scored.sort(key=lambda x: -x[0])
        chosen, n_together, n_shown = self._select(scored, units, doc_sets, articles)
        return chosen, n_together, len(scored), n_shown

    @staticmethod
    def _select(scored, units, doc_sets, articles):
        """(best passages, how many of them name all of several medicines, number of
        units in them): those that name all first, then medicines taking turns; at
        most PER_ARTICLE per article and no near-duplicate sentences. Rows of one
        table come together, as long as there is room."""
        rounds = {2: {}, 1: {}, 0: {}}
        for item in scored:
            queues = rounds[item[4]]
            queues.setdefault(None if item[4] else item[2][:1], []).append(item)
        passages, per_article, kept, n_shown, n_together = [], {}, [], 0, 0
        rows_of = {}  # table -> (its passage, the rows of it that were found)
        for queues in rounds.values():
            while len(passages) < MAX_PASSAGES and any(queues.values()):
                for queue in queues.values():
                    while queue:
                        _s, ui, named, matched, together = queue.pop(0)
                        unit = units[ui]
                        if id(unit.table) in rows_of:
                            passage, found = rows_of[id(unit.table)]
                            text, notes = _table_answer(unit.table, found | {unit.row})
                            if len(text) <= TABLE_CHARS or text == passage["text"]:
                                found.add(unit.row)
                                _put_table(passage, text, notes)
                                n_shown += 1
                            continue
                        if per_article.get(unit.article, 0) >= PER_ARTICLE:
                            continue
                        if unit.table is None:
                            terms = doc_sets[ui]
                            if any(
                                len(terms & k) >= 0.8 * len(terms | k) for k in kept
                            ):
                                continue
                            kept.append(terms)
                        per_article[unit.article] = per_article.get(unit.article, 0) + 1
                        passages.append(
                            _passage(len(passages) + 1, articles[unit.article], unit)
                        )
                        n_shown += 1
                        if unit.row is not None:
                            rows_of[id(unit.table)] = passages[-1], {unit.row}
                        n_together += together == 2
                        if named:
                            passages[-1]["medicine"] = " + ".join(named)
                        passages[-1]["matched_terms"] = matched
                        break
                    if len(passages) >= MAX_PASSAGES:
                        break
        return passages, n_together, n_shown


def _put_table(passage, text, notes):
    passage["text"] = text
    if notes:
        passage["table_note"] = notes


def _passage(rank, article, unit):
    p = {
        "rank": rank,
        "pmcid": article["pmcid"],
        "article": article["title"],
        "year": article["year"],
        "article_type": article["type"],
        "section": unit.section,
        "kind": unit.kind,
    }
    if unit.table is not None:
        found = None if unit.row is None else {unit.row}
        _put_table(p, *_table_answer(unit.table, found))
        return p
    p["text"] = cut(unit.text, TEXT_CHARS)
    before, after = unit.context
    if before:
        p["before"] = cut(before, CONTEXT_CHARS, end=False)
    if after:
        p["after"] = cut(after, CONTEXT_CHARS)
    return p
