# medlineplus_tool.py

import difflib
import functools
import re
import unicodedata
import xml.etree.ElementTree as ET
from typing import Any, Dict, Optional

import requests
import xmltodict

from .answer_status import with_success_status
from .base_tool import BaseTool
from .http_utils import quote_value, upstream_reason_suffix
from .logging_config import get_logger
from .tool_registry import register_tool

logger = get_logger("MedlinePlusRESTTool")

_HTML_TAG_RE = re.compile(r"<[^>]+>")

# The wsearch service wraps every term match in <span class="qt0">...</span>
# highlight markup in the flat `brief`/`all` content nodes. The same text in
# the `topic` <health-topic> record carries no such markup, so stripping the
# spans (keeping their inner text) makes the three rettypes agree.
_HIGHLIGHT_SPAN_RE = re.compile(r"</?span[^>]*>")

# NLM's wsearch endpoint accepts any `db` value but only actually serves the
# two health-topic databases; every query against the other historically
# documented databases returns <count>0</count>. Verified live (2026-08) for
# drugs / drugsSpanish / genetics / medicalTests / medicalEncyclopedia across
# the terms aspirin, cancer, heart, BRCA1, diabetes and vitamin -- all zero,
# while healthTopics/healthTopicsSpanish return hundreds of hits for the same
# terms. The values stay accepted so existing callers keep working; they just
# now get an explanation instead of a generic "no results".
_SERVED_SEARCH_DBS = ("healthTopics", "healthTopicsSpanish")

# The genetics endpoints take a page slug ("alport-syndrome", "brca1"), not a
# name: "Alport syndrome" 404s although the page exists. MedlinePlus publishes
# every condition and gene page, with its title and other names, in one index
# (about 1,300 conditions and 1,500 genes, 0.8 MB), so a name can be resolved
# to its page, and a name with no page answered with the closest names.
_GENETICS_INDEX_URL = "https://medlineplus.gov/download/TopicIndex.xml"
_GENETICS_TOOLS = {
    "MedlinePlus_get_genetics_condition_by_name": "condition",
    "MedlinePlus_get_genetics_gene_by_name": "gene",
}


def _name_key(text: str) -> str:
    """Case-, accent- and punctuation-insensitive form of a page name."""
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = re.sub(r"'s\b", "", text)
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text).split())


@functools.lru_cache(maxsize=1)
def _genetics_pages() -> Dict[str, Dict[str, Any]]:
    """{kind: {"slugs": {slug: title}, "names": {name_key: slug}}} from the
    MedlinePlus Genetics index. A failed download raises (and is not cached)."""
    response = requests.get(_GENETICS_INDEX_URL, timeout=30)
    response.raise_for_status()
    root = ET.fromstring(response.content)
    pages = {kind: {"slugs": {}, "names": {}} for kind in ("condition", "gene")}
    for topic in root.iter("topic"):
        match = re.search(
            r"/genetics/(condition|gene)/([^/]+)/?$", topic.findtext("url") or ""
        )
        if not match:
            continue
        kind, slug = match.groups()
        title = (topic.findtext("title") or "").strip()
        names = [title] + [o.text or "" for o in topic.iter("other_name")]
        if kind == "gene" and ":" in title:
            # "AAAS: aladin WD repeat nucleoporin" -> the symbol and the full name
            names += [part.strip() for part in title.split(":", 1)]
        pages[kind]["slugs"][slug] = title
        for name in names:
            key = _name_key(name)
            if key:
                pages[kind]["names"].setdefault(key, slug)
    return pages


@register_tool("MedlinePlusRESTTool")
class MedlinePlusRESTTool(BaseTool):
    """
    MedlinePlus REST API tool class.
    Supports health topic search, code lookup, genetics information retrieval, etc.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.timeout = 10
        self.endpoint_template = tool_config["fields"]["endpoint"]
        self.param_schema = tool_config["parameter"]["properties"]

    # MedlinePlus's genetics download endpoints are case-sensitive on the
    # identifier segment: an uppercase gene symbol (e.g. "FBN1.json") 200s
    # but silently serves XML instead of the requested JSON, forcing a much
    # buggier XML-fallback parse path (confirmed live). Lowercasing matches
    # the convention already used for condition names (e.g.
    # "marfan-syndrome") and routes both endpoints through the same
    # reliably-correct real-JSON response shape.
    _LOWERCASE_URL_PARAMS = {"gene", "condition"}

    def _build_url(self, arguments: dict) -> str:
        """Build complete URL"""
        url_path = self.endpoint_template
        placeholders = re.findall(r"\{([^{}]+)\}", url_path)

        for ph in placeholders:
            if ph not in arguments:
                return {
                    "status": "error",
                    "error": f"Missing required parameter '{ph}'",
                }
            value = str(arguments[ph])
            if ph in self._LOWERCASE_URL_PARAMS:
                value = value.lower()
            url_path = url_path.replace(f"{{{ph}}}", quote_value(value))

        return url_path

    @staticmethod
    def _paragraph_text(p) -> str:
        """A <html:p> paragraph from xmltodict is a bare string when it has
        no nested inline tag, or a dict when it does (e.g. <html:i>FMR1</html:i>
        splits into {"html:i": "FMR1", "#text": "The  gene provides..."} --
        xmltodict keeps the surrounding text but drops the inline tag's own
        text from "#text", leaving a double-space gap where it belongs).
        Reinsert the inline text into that gap instead of losing the word."""
        if isinstance(p, str):
            return p
        if not isinstance(p, dict):
            return ""
        text = p.get("#text", "")
        inline = next(
            (v for k, v in p.items() if k != "#text" and isinstance(v, str)), None
        )
        if inline and "  " in text:
            text = text.replace("  ", f" {inline} ", 1)
        return text

    def _extract_text_content(self, text_item: dict) -> str:
        """Extract content from text item"""
        if not isinstance(text_item, dict):
            return ""

        text = text_item.get("text", {})
        if not isinstance(text, dict):
            return ""

        html = text.get("html", "")
        if isinstance(html, dict) and "html:p" in html:
            paragraphs = html["html:p"]
            if not isinstance(paragraphs, list):
                paragraphs = [paragraphs]
            # Confirmed live: paragraphs without a nested inline tag parse as
            # bare strings, not dicts -- the previous `isinstance(p, dict)`
            # filter silently dropped every such paragraph (e.g. lost the
            # entire middle paragraph of FMR1's "function" description).
            return "\n".join(self._paragraph_text(p) for p in paragraphs)
        if isinstance(html, str):
            return _HTML_TAG_RE.sub("", html.replace("</p>", "\n")).strip()
        return ""

    @staticmethod
    def _strip_highlight(value: Any) -> str:
        """Drop the wsearch term-highlight <span> wrappers, keeping their text."""
        if not isinstance(value, str):
            return ""
        return _HIGHLIGHT_SPAN_RE.sub("", value).strip()

    @staticmethod
    def _as_list(node: Any) -> list:
        """xmltodict gives a single repeated element as a bare dict/str and a
        repeated one as a list; normalise both to a list."""
        if node is None:
            return []
        return node if isinstance(node, list) else [node]

    @classmethod
    def _health_topic_links(cls, health_topic: dict) -> Dict[str, Any]:
        """Surface the wsearch <health-topic> record's cross-references and
        link sets, which the flat title/summary/groups view dropped.

        Measured live (db=healthTopics, term=diabetes): the record carries a
        MeSH descriptor (mesh-heading -> D003920 'Diabetes Mellitus'), a list
        of authoritative external resources (site -> title, url, organization),
        related MedlinePlus topics (related-topic), the responsible NIH
        institute (primary-institute), other-language editions and the search
        see-references -- none of which reached the caller, who had no other
        tool to recover them from.
        """
        mesh_headings = []
        for heading in cls._as_list(health_topic.get("mesh-heading")):
            if not isinstance(heading, dict):
                continue
            descriptor = heading.get("descriptor")
            if isinstance(descriptor, dict):
                mesh_headings.append(
                    {
                        "id": descriptor.get("@id", ""),
                        "term": descriptor.get("#text", ""),
                    }
                )
            elif isinstance(descriptor, str):
                mesh_headings.append({"id": "", "term": descriptor})

        sites = []
        for site in cls._as_list(health_topic.get("site")):
            if not isinstance(site, dict):
                continue
            categories = [
                c.get("#text", "") if isinstance(c, dict) else c
                for c in cls._as_list(site.get("information-category"))
            ]
            sites.append(
                {
                    "title": site.get("@title", ""),
                    "url": site.get("@url", ""),
                    # A linked page can be published by more than one body,
                    # and MedlinePlus then repeats <organization>, which the
                    # XML reader turns into a list -- 5 of the 624 sites in
                    # one "diabetes" answer, e.g. RSNA with the American
                    # College of Radiology. Passed through, the field was a
                    # string on most rows and a list on those, which is the
                    # one shape a caller cannot read. Always a list.
                    "organization": [
                        org
                        for org in cls._as_list(site.get("organization"))
                        if isinstance(org, str) and org
                    ],
                    "categories": [c for c in categories if c],
                }
            )

        related_topics = []
        for related in cls._as_list(health_topic.get("related-topic")):
            if isinstance(related, dict):
                related_topics.append(
                    {
                        "title": related.get("#text", ""),
                        "url": related.get("@url", ""),
                    }
                )
            elif isinstance(related, str):
                related_topics.append({"title": related, "url": ""})

        other_languages = []
        for other in cls._as_list(health_topic.get("other-language")):
            if isinstance(other, dict):
                other_languages.append(
                    {
                        "language": other.get("#text", ""),
                        "url": other.get("@url", ""),
                    }
                )

        see_references = [
            ref.get("#text", "") if isinstance(ref, dict) else ref
            for ref in cls._as_list(health_topic.get("see-reference"))
        ]

        institute = health_topic.get("primary-institute")
        if isinstance(institute, dict):
            primary_institute = {
                "name": institute.get("#text", ""),
                "url": institute.get("@url", ""),
            }
        elif isinstance(institute, str):
            primary_institute = {"name": institute, "url": ""}
        else:
            primary_institute = {}

        return {
            "mesh_headings": mesh_headings,
            "sites": sites,
            "related_topics": related_topics,
            "other_languages": other_languages,
            "see_references": [r for r in see_references if r],
            "primary_institute": primary_institute,
        }

    @staticmethod
    def _split_document_content(doc: dict):
        """Split a <document>'s <content> nodes into the structured
        <health-topic> record (rettype=topic / all) and a name -> [text] map
        of the flat content nodes (rettype=brief / all).

        rettype=topic yields exactly one <content name="healthTopic"> node,
        which xmltodict collapses to a bare dict; brief yields several flat
        <content name="..."> nodes (a list); all yields both in one list.
        The old code only ever looked at the dict shape, so every brief/all
        document was silently discarded.
        """
        content = doc.get("content", {})
        if isinstance(content, dict):
            entries = [content]
        elif isinstance(content, list):
            entries = [c for c in content if isinstance(c, dict)]
        else:
            entries = []

        health_topic = {}
        flat: dict[str, list] = {}
        for entry in entries:
            nested = entry.get("health-topic")
            if isinstance(nested, dict):
                health_topic = nested
                continue
            text = entry.get("#text")
            if isinstance(text, str):
                flat.setdefault(entry.get("@name", ""), []).append(text)
        return health_topic, flat

    def _format_health_topic(self, health_topic: dict, doc_url: str, doc_rank: str):
        """Format the structured <health-topic> record (rettype=topic/all)."""
        title = health_topic.get("@title", "")
        meta_desc = health_topic.get("@meta-desc", "")
        topic_url = health_topic.get("@url", doc_url)
        language = health_topic.get("@language", "")

        # Extract aliases
        also_called = health_topic.get("also-called", [])
        if isinstance(also_called, str):
            also_called = [also_called]
        elif isinstance(also_called, dict):
            also_called = [also_called.get("#text", str(also_called))]
        elif not isinstance(also_called, list):
            also_called = []

        # Extract summary
        full_summary = health_topic.get("full-summary", "")
        if isinstance(full_summary, dict):
            full_summary = str(full_summary)

        # Extract group information
        groups = health_topic.get("group", [])
        if isinstance(groups, str):
            groups = [groups]
        elif isinstance(groups, dict):
            groups = [groups.get("#text", str(groups))]
        elif not isinstance(groups, list):
            groups = []

        return {
            "title": title,
            "meta_desc": meta_desc,
            "url": topic_url,
            "language": language,
            "rank": doc_rank,
            "also_called": also_called,
            "summary": full_summary,
            "summary_length": len(str(full_summary)),
            "groups": groups,
            **self._health_topic_links(health_topic),
        }

    def _format_brief_document(
        self, flat: dict[str, list], doc_url: str, doc_rank: str, db: str
    ):
        """Format a rettype=brief document, whose fields arrive as flat
        <content name="title|altTitle|FullSummary|groupName|snippet"> nodes
        instead of a nested <health-topic> record."""

        def first(name: str) -> str:
            values = flat.get(name) or [""]
            return self._strip_highlight(values[0])

        # brief carries no meta-desc; the search snippet is the equivalent
        # short description the service offers for this rettype.
        snippet = first("snippet")
        full_summary = first("FullSummary")
        # brief carries no language attribute either; it is fixed by the db.
        if db.lower().endswith("spanish"):
            language = "Spanish"
        elif db:
            language = "English"
        else:
            language = ""

        return {
            "title": first("title"),
            "meta_desc": snippet,
            "url": doc_url,
            "language": language,
            "rank": doc_rank,
            "also_called": [
                self._strip_highlight(v)
                for v in flat.get("altTitle", [])
                if self._strip_highlight(v)
            ],
            "summary": full_summary,
            "summary_length": len(full_summary),
            "groups": [
                self._strip_highlight(v)
                for v in flat.get("groupName", [])
                if self._strip_highlight(v)
            ],
            # rettype=brief carries only the flat search fields, not the
            # structured record, so the cross-reference and link sets are
            # empty here. Returned anyway so all three rettypes share one set
            # of keys (use rettype=topic or all to populate them).
            "mesh_headings": [],
            "sites": [],
            "related_topics": [],
            "other_languages": [],
            "see_references": [],
            "primary_institute": {},
        }

    @staticmethod
    def _no_documents_error(arguments: dict[str, Any]) -> str:
        """Explain an empty result set, naming the real cause when the caller
        targeted a `db` that wsearch accepts but never serves."""
        db = str(arguments.get("db", "") or "")
        term = str(arguments.get("term", "") or "")
        if db and db not in _SERVED_SEARCH_DBS:
            return (
                f"MedlinePlus wsearch does not serve `db={db}`; only "
                f"{' and '.join(_SERVED_SEARCH_DBS)} return results. The service "
                f"accepts the request but always answers with count=0, so this is "
                f"not a 'no match for your term' result. Retry with "
                f"db=healthTopics (or db=healthTopicsSpanish)."
            )
        where = f" in db={db}" if db else ""
        for_term = f" for term '{term}'" if term else ""
        return f"MedlinePlus returned no matching documents{for_term}{where} (count=0)."

    def _format_response(
        self,
        response: Any,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        """Format response content"""
        if not isinstance(response, dict):
            return {"raw_response": response}

        # Extract text content
        def get_text_content(data, role):
            text_list = data.get("text-list", [])
            if isinstance(text_list, dict):
                text_list = [text_list]
            for item in text_list:
                if isinstance(item, dict) and "text" in item:
                    text = item["text"]
                    if text.get("text-role") == role:
                        return self._extract_text_content(item)
            return ""

        # MedlinePlus genetics list fields arrive in two shapes depending on
        # the parse path (confirmed live): real JSON gives a top-level *list*
        # of single-key wrapper dicts (e.g. [{"related-gene": {...}}, ...]),
        # while the XML fallback (xmltodict) collapses the same data to a
        # *dict* ({"related-gene": [...] or {...}}). Normalize both to a flat
        # list of entries.
        def unwrap_entries(data, list_key, item_key):
            raw = data.get(list_key, [])
            if isinstance(raw, dict):
                entries = raw.get(item_key, [])
                return entries if isinstance(entries, list) else [entries]
            if isinstance(raw, list):
                return [w.get(item_key) if isinstance(w, dict) else w for w in raw]
            return []

        def get_list_items(
            data, list_key, item_key, name_key="name", url_key="ghr-page"
        ):
            formatted = []
            for item in unwrap_entries(data, list_key, item_key):
                if isinstance(item, dict):
                    name = item.get(name_key, "")
                    url = item.get(url_key, "")
                    formatted.append(f"{name} ({url})" if url else name)
            return formatted

        def get_synonyms(data):
            return [
                s
                for s in unwrap_entries(data, "synonym-list", "synonym")
                if isinstance(s, str)
            ]

        def get_entries(data, list_key, item_key, name_key="name"):
            """The same list get_list_items formats, unsquashed.

            `get_list_items` returns "APOE (https://...)" -- one string per
            entry -- so the symbol and the page can only be recovered by
            parsing. These rows carry them as fields.
            """
            rows = []
            for item in unwrap_entries(data, list_key, item_key):
                if isinstance(item, dict):
                    rows.append(
                        {
                            "name": item.get(name_key) or "",
                            "url": item.get("ghr-page") or "",
                        }
                    )
            return rows

        def get_db_keys(data):
            """The codes MedlinePlus lists for the page, which were dropped.

            Alzheimer disease carries 19: GTR concept ids, four ICD-10-CM
            codes, MeSH, OMIM and SNOMED CT. APOE carries NCBI Gene 348 and
            OMIM 107741. Without them the page cannot be joined to anything.
            """
            rows = []
            for item in unwrap_entries(data, "db-key-list", "db-key"):
                if isinstance(item, dict):
                    rows.append(
                        {"database": item.get("db") or "", "key": item.get("key") or ""}
                    )
            return rows

        # Format response based on tool type
        if tool_name == "MedlinePlus_search_topics_by_keyword":
            arguments = arguments or {}
            logger.debug("MedlinePlus raw search response: %s", response)

            # Extract topic information from XML structure
            nlm_result = response.get("nlmSearchResult", {})
            if not nlm_result:
                return {"status": "error", "error": "nlmSearchResult node not found"}

            # Get document list
            result_list = nlm_result.get("list", {})
            document_list = result_list.get("document", [])

            # Ensure document_list is a list
            if isinstance(document_list, dict):
                document_list = [document_list]

            db = str(arguments.get("db", "") or "")
            formatted_topics = []
            for doc in document_list:
                if not isinstance(doc, dict):
                    continue
                # Get document basic info
                doc_url = doc.get("@url", "")
                doc_rank = doc.get("@rank", "")

                health_topic, flat = self._split_document_content(doc)
                if health_topic:
                    # rettype=topic, and rettype=all (which ships the same
                    # structured record alongside the flat fields).
                    formatted_topics.append(
                        self._format_health_topic(health_topic, doc_url, doc_rank)
                    )
                elif flat:
                    # rettype=brief: only the flat content nodes are present.
                    formatted_topics.append(
                        self._format_brief_document(flat, doc_url, doc_rank, db)
                    )

            def parse_count(value, fallback):
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return fallback

            returned = len(formatted_topics)
            total_available = parse_count(
                nlm_result.get("count", result_list.get("@num")), returned
            )
            offset = parse_count(
                nlm_result.get("retstart", result_list.get("@start")), 0
            )
            limit = parse_count(
                nlm_result.get("retmax", result_list.get("@per")), returned
            )
            if not document_list and total_available == 0:
                return {
                    "status": "error",
                    "error": self._no_documents_error(arguments),
                }
            has_more = offset + returned < total_available
            return {
                "topics": formatted_topics,
                "total_available": total_available,
                "returned": returned,
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "next_offset": offset + returned if has_more else None,
            }

        elif tool_name == "MedlinePlus_get_genetics_condition_by_name":
            inheritance = [
                p.get("memo", "")
                for p in unwrap_entries(
                    response, "inheritance-pattern-list", "inheritance-pattern"
                )
                if isinstance(p, dict)
            ]

            return {
                "name": response.get("name", ""),
                "description": get_text_content(response, "description"),
                "genes": get_list_items(
                    response, "related-gene-list", "related-gene", "gene-symbol"
                ),
                "gene_records": get_entries(
                    response, "related-gene-list", "related-gene", "gene-symbol"
                ),
                "inheritance": inheritance,
                "inheritance_patterns": [
                    {"code": p.get("code", ""), "pattern": p.get("memo", "")}
                    for p in unwrap_entries(
                        response, "inheritance-pattern-list", "inheritance-pattern"
                    )
                    if isinstance(p, dict)
                ],
                "synonyms": get_synonyms(response),
                "cross_references": get_db_keys(response),
                "reviewed": response.get("reviewed", ""),
                "published": response.get("published", ""),
                "ghr_page": response.get("ghr_page", ""),
            }

        elif tool_name == "MedlinePlus_get_genetics_gene_by_name":
            # Real JSON responses have the gene's fields at the top level
            # (no "gene-summary" wrapper) -- that wrapper only exists in the
            # XML-parsed shape. Fall back to `response` itself so both
            # shapes work.
            gene_summary = response.get("gene-summary", response)
            return {
                "name": gene_summary.get("name", ""),
                # `name` is the protein name -- "apolipoprotein E" for a
                # request for APOE -- and the symbol is a field of its own.
                "gene_symbol": gene_summary.get("gene-symbol", ""),
                "function": get_text_content(gene_summary, "function"),
                "health_conditions": get_list_items(
                    gene_summary,
                    "related-health-condition-list",
                    "related-health-condition",
                ),
                "health_condition_records": get_entries(
                    gene_summary,
                    "related-health-condition-list",
                    "related-health-condition",
                ),
                "synonyms": get_synonyms(gene_summary),
                "cross_references": get_db_keys(gene_summary),
                "reviewed": gene_summary.get("reviewed", ""),
                "published": gene_summary.get("published", ""),
                "ghr_page": gene_summary.get("ghr-page", ""),
            }

        elif tool_name == "MedlinePlus_connect_lookup_by_code":
            # Handle both JSON and XML response from Connect API
            feed = response.get("feed", {})
            entries = feed.get("entry", [])

            # Ensure entries is a list
            if isinstance(entries, dict):
                entries = [entries]

            if not entries:
                return {
                    "status": "error",
                    "error": "No matching code information found",
                }

            formatted_responses = []
            for entry in entries:
                # Extract title - handle both JSON and XML formats
                title = entry.get("title", "")
                if isinstance(title, dict):
                    # JSON format: {"_value": "...", "type": "text"}
                    # XML format: {"#text": "..."}
                    title = title.get("_value", title.get("#text", str(title)))

                # Extract link - handle both JSON and XML formats
                link = entry.get("link", {})
                url = ""
                if isinstance(link, dict):
                    # JSON format: {"href": "..."}
                    # XML format: {"@href": "..."}
                    url = link.get("href", link.get("@href", ""))
                elif isinstance(link, list):
                    # Multiple links, get the first one
                    if link:
                        url = link[0].get("href", link[0].get("@href", ""))

                # Extract summary - handle both JSON and XML formats
                summary_data = entry.get("summary", {})
                summary = ""
                if isinstance(summary_data, dict):
                    # JSON format: {"_value": "...", "type": "html"}
                    # XML format: {"#text": "..."}
                    summary = summary_data.get("_value", summary_data.get("#text", ""))
                elif isinstance(summary_data, str):
                    summary = summary_data

                links = link if isinstance(link, list) else ([link] if link else [])
                updated = entry.get("updated")
                if isinstance(updated, dict):
                    updated = updated.get("_value", updated.get("#text"))
                entry_id = entry.get("id")
                if isinstance(entry_id, dict):
                    entry_id = entry_id.get("_value", entry_id.get("#text"))

                formatted_responses.append(
                    {
                        "title": title,
                        "summary": summary,
                        "summary_length": len(summary),
                        "url": url,
                        # A Connect entry can carry several links (patient and
                        # provider pages, other languages); only the first was
                        # reported and the rest were not mentioned.
                        "links": [
                            {
                                "url": item.get("href", item.get("@href", "")),
                                "rel": item.get("rel", item.get("@rel", "")),
                                "title": item.get("title", item.get("@title", "")),
                            }
                            for item in links
                            if isinstance(item, dict)
                        ],
                        "updated": updated,
                        "entry_id": entry_id,
                    }
                )

            # The feed echoes how MedlinePlus read the request: the code system
            # OID resolved to a name ("ICD10CM"), the code it searched, and
            # whether the patient or the provider page set was returned. The
            # tool takes an OID, so this is the only confirmation that the OID
            # meant what the caller intended.
            feed_categories = feed.get("category", [])
            if isinstance(feed_categories, dict):
                feed_categories = [feed_categories]
            query_echo = {}
            for category in feed_categories:
                if not isinstance(category, dict):
                    continue
                scheme = category.get("scheme") or category.get("@scheme")
                term = category.get("term", category.get("@term"))
                if scheme:
                    query_echo[str(scheme)] = term
            subtitle = feed.get("subtitle")
            if isinstance(subtitle, dict):
                subtitle = subtitle.get("_value", subtitle.get("#text"))

            return {
                "responses": formatted_responses,
                "returned": len(formatted_responses),
                "resolved_query": {
                    "code": query_echo.get("mainSearchCriteria.v.c"),
                    "code_system": query_echo.get("mainSearchCriteria.v.cs"),
                    "display_name": query_echo.get("mainSearchCriteria.v.dn"),
                    "information_recipient": query_echo.get("informationRecipient"),
                },
                "resolved_query_description": subtitle,
            }

        elif tool_name == "MedlinePlus_get_genetics_index":
            # The index nests its pages one level down: four section topics
            # (Conditions, Genes, Chromosomes, Handbook) each hold their pages
            # under <topics><topic>, and a page's name is its <title>. Reading
            # only the top level returned the 4 sections with an empty name.
            def as_list(node):
                if node is None:
                    return []
                return node if isinstance(node, list) else [node]

            index = response.get("genetics_home_reference_topic_list") or {}
            topics = []
            for section in as_list(index.get("topic")):
                if not isinstance(section, dict):
                    continue
                category = section.get("@id") or section.get("title") or ""
                pages = (section.get("topics") or {}).get("topic")
                for page in as_list(pages):
                    if isinstance(page, dict):
                        topics.append(
                            {
                                "name": page.get("title") or "",
                                "url": page.get("url") or "",
                                "category": category,
                            }
                        )
            if not topics:
                return {"error": "No genetics topics found"}

            # The whole index is 2,965 pages and about 400 KB of JSON, which a
            # caller after one section should not have to receive to read.
            # An unknown name is refused rather than ignored, so a typo cannot
            # look like an empty section.
            sections = list(dict.fromkeys(row["category"] for row in topics))
            wanted = str((arguments or {}).get("category", "") or "").strip()
            if not wanted:
                return {"topics": topics, "count": len(topics)}
            match = next((s for s in sections if s.lower() == wanted.lower()), None)
            if match is None:
                return {
                    "error": (
                        f"Unknown category {wanted!r}. "
                        f"The index has: {', '.join(sections)}."
                    )
                }
            kept = [row for row in topics if row["category"] == match]
            # total says what a filtered answer left out, so a short list is
            # never mistaken for the whole index.
            return {
                "topics": kept,
                "count": len(kept),
                "category": match,
                "total": len(topics),
            }

        return {"raw_response": response}

    @staticmethod
    def _resolve_genetics_page(kind: str, value: str):
        """``(slug, resolved_note)`` for a condition or gene name or slug, or
        an error dict naming the closest pages when MedlinePlus has none."""
        text = str(value).strip()
        try:
            pages = _genetics_pages()[kind]
        except (requests.RequestException, ET.ParseError, TypeError, ValueError) as exc:
            # unreachable, or not the XML index
            logger.debug("MedlinePlus genetics index unavailable: %s", exc)
            # Without the index, the best guess is the slug form of the name.
            return "-".join(_name_key(text).split()), None
        if text.lower() in pages["slugs"]:
            return text.lower(), None
        key = _name_key(text)
        slug = pages["names"].get(key)
        if slug is not None:
            return slug, {"query": text, "page": pages["slugs"][slug]}
        containing = [
            pages["slugs"][s]
            for name, s in pages["names"].items()
            if key and f" {key} " in f" {name} "
        ]
        close = [
            pages["slugs"][pages["names"][name]]
            for name in difflib.get_close_matches(
                key, list(pages["names"]), n=5, cutoff=0.75
            )
        ]
        suggestions = list(dict.fromkeys(close + containing))[:8]
        if suggestions:
            hint = (
                "Call again with one of the suggested names; "
                "MedlinePlus_get_genetics_index lists every page."
            )
        else:
            hint = (
                "MedlinePlus Genetics covers about 1,300 genetic conditions and "
                "1,500 genes; this one is not among them."
            )
        if kind == "condition":
            # Agents ask the genetics endpoint for common diseases too.
            hint += (
                " For a condition that is not a genetic disorder, "
                "MedlinePlus_search_topics_by_keyword searches MedlinePlus's "
                "general health topics."
            )
        return None, {
            "status": "error",
            "error": f"MedlinePlus Genetics has no {kind} page named '{text}'.",
            "suggestions": suggestions,
            "hint": hint,
        }

    def run(self, arguments: dict):
        """Execute tool call"""
        # Apply default values for optional parameters
        for key, prop in self.param_schema.items():
            if key not in arguments and "default" in prop:
                arguments[key] = prop["default"]

        resolved = None
        kind = _GENETICS_TOOLS.get(self.tool_config.get("name"))
        if kind and arguments.get(kind):
            slug, resolved = self._resolve_genetics_page(kind, arguments[kind])
            if slug is None:
                return resolved
            arguments = dict(arguments, **{kind: slug})

        # Build URL
        url = self._build_url(arguments)
        if isinstance(url, dict) and "error" in url:
            return url

        # Diagnostics go to the shared ToolUniverse logger at DEBUG level
        # (enable with TOOLUNIVERSE_LOG_LEVEL=DEBUG). They used to be bare
        # print() calls, which polluted stdout on every single call and
        # corrupted any consumer parsing the tool's JSON payload from there.
        logger.debug("Request URL: %s", url)

        # Make request
        try:
            resp = requests.get(url, timeout=self.timeout)
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"MedlinePlus returned non-200 status code: "
                    f"{resp.status_code}{upstream_reason_suffix(resp)}",
                }

            logger.debug(
                "Response status: %s, length: %s characters",
                resp.status_code,
                len(resp.text),
            )
            logger.debug("First 500 characters of response: %s", resp.text[:500])

            # Improved parsing logic
            tool_name = self.tool_config["name"]
            response_text = resp.text.strip()

            # Decide parsing method based on tool type and content format
            format_arg = arguments.get("format", "")
            if url.endswith(".json") or (format_arg in ["json", "application/json"]):
                # JSON format
                try:
                    response = resp.json()
                    logger.debug("Parsed as: JSON")
                except Exception:
                    # If JSON parsing fails, fall back to XML
                    response = xmltodict.parse(resp.text)
                    logger.debug("Parsed as: XML -> Dictionary (fallback)")
            elif (
                url.endswith(".xml")
                or response_text.startswith("<?xml")
                or (format_arg in ["xml", "text/xml"])
            ):
                # XML format
                response = xmltodict.parse(resp.text)
                logger.debug("Parsed as: XML -> Dictionary")
            elif tool_name == "MedlinePlus_search_topics_by_keyword":
                # Search tool defaults to XML
                response = xmltodict.parse(resp.text)
                logger.debug("Parsed as: XML -> Dictionary (Search tool)")
            elif tool_name == "MedlinePlus_get_genetics_index":
                # Genetics index defaults to XML
                response = xmltodict.parse(resp.text)
                logger.debug("Parsed as: XML -> Dictionary (Genetics index)")
            else:
                # Other cases keep original text
                response = resp.text
                logger.debug("Parsed as: Plain text")

            if isinstance(response, dict):
                logger.debug("Top-level dictionary keys: %s", list(response.keys()))

            result = self._format_response(response, tool_name, arguments)
            if resolved and isinstance(result, dict):
                result["resolved_name"] = resolved
            # `_format_response` says `status` on each of its refusals and on
            # none of the records it formats.
            return with_success_status(result)

        except requests.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to request MedlinePlus: {str(e)}",
            }

    # Tool methods
    def search_topics_by_keyword(
        self,
        term: str,
        db: str,
        rettype: str = "topic",
        retstart: int = 0,
        retmax: int = 10,
    ) -> Dict[str, Any]:
        return self.run(
            {
                "term": term,
                "db": db,
                "rettype": rettype,
                "retstart": retstart,
                "retmax": retmax,
            }
        )

    def connect_lookup_by_code(
        self,
        cs: str,
        c: str,
        dn: Optional[str] = None,
        language: str = "en",
        format: str = "json",
    ) -> Any:
        args = {"cs": cs, "c": c, "language": language, "format": format}
        if dn:
            args["dn"] = dn
        return self.run(args)

    def get_genetics_condition_by_name(
        self, condition: str, format: str = "json"
    ) -> Any:
        return self.run({"condition": condition, "format": format})

    def get_genetics_gene_by_name(self, gene: str, format: str = "json") -> Any:
        return self.run({"gene": gene, "format": "json"})

    def get_genetics_index(self) -> Any:
        return self.run({})
