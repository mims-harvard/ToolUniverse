"""DBLP Computer Science Bibliography, through its public SPARQL service.

dblp.org's search API answers programs with a browser check. DBLP offers the
same records to programs at sparql.dblp.org, updated daily, without a key.
"""

import re

import requests

from .base_tool import BaseTool
from .http_utils import bot_challenge
from .provider_rate_limit import enforce_provider_rate_limit
from .tool_registry import register_tool

SPARQL_URL = "https://sparql.dblp.org/sparql"

_PREFIXES = """PREFIX dblp: <https://dblp.org/rdf/schema#>
PREFIX ql: <http://qlever.cs.uni-freiburg.de/builtin-functions/>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
"""

# DBLP class -> (name in DBLP's search, normalized type). First match wins:
# a preprint is both Article and Informal.
_TYPES = (
    ("Informal", "Informal and Other Publications", "informal-publication"),
    ("Data", "Data and Artifacts", "data-or-artifact"),
    ("Reference", "Reference Works", "reference-work"),
    ("Editorship", "Editorship", "editorship"),
    ("Incollection", "Parts in Books or Collections", "book-chapter"),
    ("Inproceedings", "Conference and Workshop Papers", "conference-paper"),
    ("Article", "Journal Articles", "journal-article"),
    ("Book", "Books and Theses", "book-or-thesis"),
)

_VENUE_TYPES = {
    "Conference": "Conference or Workshop",
    "Journal": "Journal",
    "Series": "Book Series",
    "Repository": "Repository",
}

_FIELD_WORD = re.compile(r"\b(author|venue|year):([^\s:]+):?", re.IGNORECASE)


def _local(uri):
    return uri.rsplit("#", 1)[-1]


def _text_words(text):
    """Index words of a query; a trailing $ asks for the whole word."""
    words = []
    for word, exact in re.findall(r"(\w+)(\$?)", text.replace("_", " ")):
        # A one-letter prefix matches most of DBLP; take it as a word.
        words.append(word.lower() + ("" if exact or len(word) == 1 else "*"))
    return words


def _literal(prop, words, n, subject="?p"):
    """Triples matching records whose one `prop` value holds all the words."""
    return (
        f"{subject} dblp:{prop} ?v{n} . ?m{n} ql:contains-entity ?v{n} . "
        f'?m{n} ql:contains-word "{" ".join(words)}" .'
    )


def _author(words, n):
    return f"?p dblp:hasSignature ?s{n} . " + _literal(
        "signatureDblpName", words, n, f"?s{n}"
    )


def _publication_pattern(query):
    """Every word must occur in the title, an author name, the venue or year."""
    blocks = []

    def add(alternatives):
        n = len(blocks)
        union = " UNION ".join("{ " + a(n) + " }" for a in alternatives)
        blocks.append(f"{{ SELECT DISTINCT ?p WHERE {{ {union} }} }}")

    def in_year(year):
        return lambda n: f'?p dblp:yearOfPublication "{year}"^^xsd:gYear .'

    for field, value in _FIELD_WORD.findall(query):
        words = _text_words(value)
        if not words:
            continue
        if field.lower() == "author":
            add([lambda n, w=words: _author(w, n)])
        elif field.lower() == "venue":
            add([lambda n, w=words: _literal("publishedIn", w, n)])
        elif re.fullmatch(r"\d{4}", value):
            add([in_year(value)])
        else:
            raise _DBLPError(
                f"'year:{value}' is not one four-digit year",
                "Use 'year:2017', or the plain words '2016|2017' for either year.",
            )
    for token in _FIELD_WORD.sub(" ", query).split():
        # DBLP's "a|b" means either word.
        choices = [w for w in map(_text_words, token.split("|")) if w]
        # "self-attention" is two index words; each must occur.
        for position in range(max((len(c) for c in choices), default=0)):
            alternatives = []
            for choice in choices:
                word = choice[min(position, len(choice) - 1)]
                alternatives += [
                    lambda n, w=word: _literal("title", [w], n),
                    lambda n, w=word: _author([w], n),
                    lambda n, w=word: _literal("publishedIn", [w], n),
                ]
                if re.fullmatch(r"(1[89]|20)\d\d\*?", word):
                    alternatives.append(in_year(word.rstrip("*")))
            add(alternatives)
    return " ".join(blocks)


@register_tool("DBLPTool")
class DBLPTool(BaseTool):
    """
    Search DBLP Computer Science Bibliography for publications, authors, venues.
    """

    def __init__(self, tool_config, base_url=SPARQL_URL):
        super().__init__(tool_config)
        self.base_url = base_url
        self.operation = (tool_config.get("fields") or {}).get(
            "operation", "publications"
        )

    def run(self, arguments):
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            return {"status": "error", "error": "`query` parameter is required."}
        limit = arguments.get("limit", 10)
        offset = arguments.get("offset", 0)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 1000
        ):
            return {
                "status": "error",
                "error": "limit must be an integer between 1 and 1000",
                "parameter": "limit",
            }
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {
                "status": "error",
                "error": "offset must be a non-negative integer",
                "parameter": "offset",
            }
        if not re.search(r"\w", query):
            return {"status": "error", "error": "`query` holds no word to search."}
        search = {
            "authors": self._search_authors,
            "venues": self._search_venues,
        }.get(self.operation, self._search)
        try:
            return search(query, limit, offset)
        except _DBLPError as e:
            return e.result

    # ---- transport -------------------------------------------------------
    def _select(self, sparql):
        """Rows of a SELECT, each a {variable: text} mapping."""
        try:
            # DBLP refuses a burst hard. Measured 2026-10-03 against its search
            # API: the 4th request in a row answered 429 and later ones failed
            # to connect at all. It publishes no rate-limit header, hence 1/s.
            enforce_provider_rate_limit("dblp", "", 1.0)
            response = requests.post(
                self.base_url,
                data={"query": _PREFIXES + sparql},
                headers={"Accept": "application/sparql-results+json"},
                timeout=60,
            )
        except requests.RequestException as e:
            raise _DBLPError("Network error calling DBLP", str(e)) from e
        # Before the status check: the check page can come with 200 or 202.
        challenge = bot_challenge(response)
        if challenge:
            raise _DBLPError(
                f"DBLP is not reachable programmatically: {challenge}.",
                "Use Crossref_search_works, SemanticScholar_search_papers "
                "or openalex_search_works instead.",
            )
        if response.status_code != 200:
            raise _DBLPError(
                f"DBLP API error {response.status_code}", str(response.reason)
            )
        try:
            bindings = response.json()["results"]["bindings"]
        except (ValueError, KeyError, TypeError) as e:
            raise _DBLPError("DBLP returned something other than results") from e
        return [{k: v.get("value") for k, v in row.items()} for row in bindings]

    def _page(self, pattern, extra, order, limit, offset):
        """One page of matches and how many there are in total."""
        rows = self._select(
            f"SELECT * WHERE {{ {{ SELECT (COUNT(DISTINCT ?p) AS ?total) "
            f"WHERE {{ {pattern} }} }} {pattern} {extra} }} "
            f"ORDER BY {order} ?p LIMIT {limit} OFFSET {offset}"
        )
        if rows or not offset:
            return rows, int(rows[0]["total"]) if rows else 0
        count = self._select(
            f"SELECT (COUNT(DISTINCT ?p) AS ?total) WHERE {{ {pattern} }}"
        )
        return [], int(count[0]["total"]) if count else 0

    def _describe(self, uris, properties):
        """{uri: {property: [values]}} for the named DBLP properties."""
        found = {uri: {} for uri in uris}
        if not uris:
            return found
        names = " ".join(["rdf:type", *(f"dblp:{p}" for p in properties)])
        for row in self._select(
            f"SELECT ?p ?k ?v WHERE {{ VALUES ?p {{ {_uris(uris)} }} "
            f"VALUES ?k {{ {names} }} ?p ?k ?v }}"
        ):
            found[row["p"]].setdefault(_local(row["k"]), []).append(row["v"])
        return found

    # ---- operations ------------------------------------------------------
    def _search(self, query, limit, offset):
        phrase = " ".join(re.sub(r'["\\]', " ", query).lower().split())
        rows, total = self._page(
            _publication_pattern(query),
            "?p dblp:title ?title . OPTIONAL { ?p dblp:yearOfPublication ?year } "
            f'BIND(IF(CONTAINS(LCASE(?title), "{phrase}"), '
            "IF(STRLEN(?title) <= "
            f"{len(phrase) + 1}, 2, 1), 0) AS ?rank)",
            "DESC(?rank) DESC(?year)",
            limit,
            offset,
        )
        uris = list(dict.fromkeys(row["p"] for row in rows))
        details = self._describe(
            uris,
            (
                "documentPage",
                "primaryDocumentPage",
                "doi",
                "publishedIn",
                "publishedBy",
                "pagination",
                "publishedInJournalVolume",
            ),
        )
        authors = {uri: {} for uri in uris}
        if uris:
            for row in self._select(
                f"SELECT ?p ?o ?name ?who WHERE {{ VALUES ?p {{ {_uris(uris)} }} "
                "?p dblp:hasSignature ?s . ?s a dblp:AuthorSignature ; "
                "dblp:signatureOrdinal ?o ; dblp:signatureDblpName ?name . "
                "OPTIONAL { ?s dblp:signatureCreator ?who } }"
            ):
                author = {"text": row["name"]}
                if "/pid/" in (row.get("who") or ""):
                    author["@pid"] = row["who"].split("/pid/", 1)[1]
                authors[row["p"]][int(row["o"])] = author
        pagination = _pagination(total, len(uris), limit, offset)
        first = {row["p"]: row for row in rows}
        return [
            _paper(
                first[uri],
                details[uri],
                [a for _, a in sorted(authors[uri].items())],
                pagination,
            )
            for uri in uris
        ]

    def _search_authors(self, query, limit, offset):
        pattern = (
            "{ SELECT DISTINCT ?p WHERE { "
            + _literal("creatorName", _text_words(query), 0)
            + " } }"
        )
        rows, total = self._page(
            pattern,
            "OPTIONAL { SELECT ?p (COUNT(?w) AS ?works) WHERE { "
            f"{pattern} ?w dblp:createdBy ?p }} GROUP BY ?p }}",
            "DESC(?works)",
            limit,
            offset,
        )
        uris = list(dict.fromkeys(row["p"] for row in rows))
        works = {row["p"]: row.get("works") for row in rows}
        details = self._describe(
            uris,
            (
                "primaryCreatorName",
                "creatorName",
                "affiliation",
                "note",
                "orcid",
                "primaryHomepage",
            ),
        )
        hits = []
        for uri in uris:
            d = details[uri]
            name = (d.get("primaryCreatorName") or d.get("creatorName") or [None])[0]
            info = {"author": name, "url": uri, "publications": int(works[uri] or 0)}
            aliases = [n for n in d.get("creatorName", []) if n != name]
            if aliases:
                info["aliases"] = {"alias": aliases}
            notes = [
                {"@type": "affiliation", "text": text}
                for text in d.get("affiliation", [])
            ]
            notes += [
                {"@type": "award", "label": label, "text": text}
                for label, text in re.findall(
                    r"award \(([^)]*)\): (.+)", "\n".join(d.get("note", []))
                )
            ]
            if notes:
                info["notes"] = {"note": notes}
            for key, prop in (("orcid", "orcid"), ("homepage", "primaryHomepage")):
                if d.get(prop):
                    info[key] = d[prop][0]
            hits.append({"@id": uri.split("/pid/", 1)[-1], "info": info, "url": uri})
        return _envelope(query, hits, total, limit, offset)

    def _search_venues(self, query, limit, offset):
        words = _text_words(query)
        # The stream id holds acronyms that never made it into the title.
        ident = re.sub(r"[^a-z0-9]", "", query.lower())
        pattern = (
            "{ SELECT DISTINCT ?p WHERE { { "
            + _literal("streamTitle", words, 0)
            + " } UNION { "
            + _literal("formerStreamTitle", words, 1)
            + f' }} UNION {{ ?p a dblp:Stream . FILTER(STRENDS(STR(?p), "/{ident}")) }}'
            + " ?p a dblp:Stream } }"
        )
        rows, total = self._page(
            pattern,
            "OPTIONAL { SELECT ?p (COUNT(?w) AS ?works) WHERE { "
            f"{pattern} ?w dblp:publishedInStream ?p }} GROUP BY ?p }}",
            "DESC(?works)",
            limit,
            offset,
        )
        uris = list(dict.fromkeys(row["p"] for row in rows))
        works = {row["p"]: row.get("works") for row in rows}
        details = self._describe(
            uris, ("primaryStreamTitle", "streamTitle", "indexPage", "issn")
        )
        hits = []
        for uri in uris:
            d = details[uri]
            title = (d.get("primaryStreamTitle") or d.get("streamTitle") or [None])[0]
            info = {"venue": title}
            acronym = re.search(r"\(([^()]+)\)\s*$", title or "")
            if acronym:
                info["acronym"] = acronym.group(1)
            kinds = {_local(t) for t in d.get("type", [])}
            info["type"] = next(
                (v for k, v in _VENUE_TYPES.items() if k in kinds), None
            )
            info["url"] = (d.get("indexPage") or [uri])[0]
            info["publications"] = int(works[uri] or 0)
            if d.get("issn"):
                info["issn"] = [i.rsplit("/", 1)[-1] for i in d["issn"]]
            hits.append(
                {"@id": uri.split("/streams/", 1)[-1], "info": info, "url": uri}
            )
        return _envelope(query, hits, total, limit, offset)


class _DBLPError(Exception):
    def __init__(self, error, reason=None):
        super().__init__(error)
        self.result = {"status": "error", "error": error}
        if reason:
            self.result["reason"] = reason


def _uris(uris):
    return " ".join(f"<{uri}>" for uri in uris)


def _pagination(total, returned, limit, offset):
    has_more = offset + returned < total and returned > 0
    return {
        "total_matches": total,
        "accessible_results": total,
        "upstream_truncated": False,
        "returned": returned,
        "offset": offset,
        "requested_offset": offset,
        "limit": limit,
        "has_more": has_more,
        "next_offset": offset + returned if has_more else None,
        "truncated": has_more,
        "warning": None,
    }


def _envelope(query, hits, total, limit, offset):
    """The shape DBLP's own search API gives authors and venues."""
    return {
        "status": "success",
        "data": {
            "result": {
                "query": query,
                "hits": {
                    "@total": str(total),
                    "@computed": str(total),
                    "@sent": str(len(hits)),
                    "@first": str(offset),
                    "hit": hits,
                },
            }
        },
        "metadata": _pagination(total, len(hits), limit, offset),
    }


def _paper(row, details, authors, pagination):
    kinds = {_local(t) for t in details.get("type", [])}
    publication_type, article_type = next(
        ((name, slug) for kind, name, slug in _TYPES if kind in kinds), (None, None)
    )
    primary = details.get("primaryDocumentPage", [])
    pages = primary + [p for p in details.get("documentPage", []) if p not in primary]
    ee = pages[0] if len(pages) == 1 else pages or None
    doi = next(
        (u.split("doi.org/", 1)[1] for u in details.get("doi", []) if "doi.org/" in u),
        None,
    )
    year = row.get("year")
    venue = (details.get("publishedIn") or [None])[0]
    publisher = (details.get("publishedBy") or [None])[0]
    return {
        "title": row.get("title"),
        "abstract": None,
        "authors": authors,
        "year": int(year) if year and year.isdigit() else year,
        "venue": venue,
        "url": row["p"],
        "ee": ee,
        "doi": doi,
        # DBLP does not supply these facts. None means unknown; zero or False
        # would assert no citations or closed access.
        "citations": None,
        "open_access": None,
        "keywords": [],
        "article_type": article_type,
        "publication_type": publication_type,
        "publisher": publisher,
        "volume": (details.get("publishedInJournalVolume") or [None])[0],
        "pages": (details.get("pagination") or [None])[0],
        "withdrawn": "Withdrawn" in kinds,
        "source": "DBLP",
        "unavailable_fields": [
            "abstract",
            "citation_count",
            "open_access_status",
            "keywords",
        ],
        "search_pagination": dict(pagination),
        "data_quality": {
            "has_abstract": False,
            "has_authors": bool(authors),
            "has_journal": bool(venue),
            "has_year": bool(year),
            "has_doi": bool(doi),
            "has_citations": False,
            "has_open_access_status": False,
            "has_keywords": False,
            "has_url": True,
            "has_publication_type": bool(publication_type),
        },
    }
