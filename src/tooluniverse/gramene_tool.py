"""
Gramene REST API tool for ToolUniverse.

Gramene (https://www.gramene.org) is a curated, open-source resource for
comparative functional genomics in plants and crop species, and a designated
ELIXIR / Global Core Biodata Resource. It integrates the reference plant
genomes (rice, maize, wheat, sorghum, Arabidopsis, soybean, grape, etc.)
built on the Ensembl Plants infrastructure, together with Plant Reactome
pathways, gene trees, and species taxonomy.

This tool covers the Gramene search API (https://data.gramene.org/<release>/),
which is NOT served by the existing vertebrate-focused Ensembl, NCBI Datasets,
or Alliance tools in ToolUniverse. Use it to find plant genes across crop
genomes, resolve plant species metadata, and look up Plant Reactome pathways.

API: https://data.gramene.org/
No authentication required. Free for academic/research use.
"""

import requests
from typing import Dict, Any, List
from .base_tool import BaseTool
from .tool_registry import register_tool

# The release this tool reads. data.gramene.org keeps older releases online, so
# a pin is stable -- but it is also a pin on how much of Gramene exists. What
# each release actually answers, enumerated live 2026-12-29:
#
#   release  /maps  genes in root  /genes?q=   /taxonomy?q=  /search (Solr)
#   v61         -           -      answers     empty         -
#   v62        67     2,508,671    answers     answers       -
#   v63/v64     -           -      answers     answers       -
#   v65         -           -      HTTP 503    HTTP 503      -
#   v66/v67/v68 -           -      empty       v66 only      -
#   v69         -           -      empty       empty         answers
#   v70       267    16,127,051    empty       empty         answers
#   v71/v72     -           -      404 page    404 page      404 page
#
# So v62 answers free-text queries, but over 67 of the 267 genomes Gramene now
# carries: a species search for Arachis (peanut), Ananas (pineapple), Avena
# (oat) or Asparagus returned nothing, reported as a successful empty result,
# although Gramene carries all four. v70 is the current release -- the API root
# redirects to /v70/docs -- and on it the MongoDB collection endpoints no longer
# answer `q` at all; the gene search that does is the Solr core at /search,
# which also reports an exact numFound. Species search falls back to the
# taxonomy collection, which still answers `subset=gramene` with every genome.
GRAMENE_RELEASE = "v70"
GRAMENE_BASE = f"https://data.gramene.org/{GRAMENE_RELEASE}"
_UA = "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


@register_tool("GrameneTool")
class GrameneTool(BaseTool):
    """
    Tool for querying the Gramene plant comparative-genomics search API.

    Supported operations (fixed per wrapper via fields.operation):
    - search_genes:    search plant genes across reference crop genomes
    - search_species:  resolve plant species / taxonomy metadata
    - search_pathways: search Plant Reactome pathways and reactions
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation", "search_genes")
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": _UA, "Accept": "application/json"})

    # ---- HTTP helper -------------------------------------------------
    def _get(self, collection: str, params: Dict[str, Any]) -> Any:
        """Call a Gramene collection endpoint and return the decoded JSON list.

        Returns either the parsed list of records or an error dict.
        """
        url = f"{GRAMENE_BASE}/{collection}"
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Timeout after {self.timeout}s calling {url}",
            }
        except requests.exceptions.RequestException as exc:
            return {"status": "error", "error": f"Request failed: {exc}"}

        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"Gramene returned HTTP {resp.status_code} for {resp.url}",
            }
        ctype = resp.headers.get("content-type", "")
        # Content-type alone does not say whether a body is JSON: the Solr core
        # behind /search answers JSON labelled text/plain, and rejecting it on
        # the label made every gene search read as "the API may be
        # unavailable". Parse first, and report the label only when parsing
        # fails -- an HTML error page, for one.
        try:
            data = resp.json()
        except ValueError:
            if "html" in ctype or resp.text.lstrip().startswith("<"):
                return {
                    "status": "error",
                    "error": (
                        f"Gramene returned an HTML page, not data, for {resp.url}; "
                        "the release may no longer be served."
                    ),
                }
            return {
                "status": "error",
                "error": (
                    f"Could not decode JSON from {resp.url} "
                    f"(content-type {ctype or 'unset'})"
                ),
            }
        return data

    #: Page cap applied by this wrapper, not by Gramene: rows=500 is served
    #: (v62 /genes?q=kinase returns 500, v70 /search?q=kinase returns 500), so
    #: the earlier comment that "Gramene caps a page at 200 rows" was this
    #: wrapper's own limit attributed to the service. 500 keeps one page to a
    #: size an agent can read; `start` reaches the rest.
    _MAX_ROWS = 500

    @classmethod
    def _rows(cls, arguments: Dict[str, Any]) -> int:
        rows = arguments.get("rows")
        if rows is None:
            return 10
        try:
            return max(1, min(int(rows), cls._MAX_ROWS))
        except (TypeError, ValueError):
            return 10

    @staticmethod
    def _start(arguments: Dict[str, Any]) -> int:
        start = arguments.get("start")
        if start is None:
            return 0
        try:
            return max(0, int(start))
        except (TypeError, ValueError):
            return 0

    # ---- page assembly -----------------------------------------------
    @staticmethod
    def _page(
        records: List[Dict[str, Any]],
        rows: int,
        start: int,
        total: int,
        extra: Dict[str, Any] = None,
    ) -> Dict[str, Any]:
        """One page plus the exact total, so a caller can tell it is a page."""
        has_more = start + len(records) < total
        result = {
            "status": "success",
            "count": len(records),
            "returned": len(records),
            "total": total,
            "rows": rows,
            "start": start,
            "has_more": has_more,
            "truncated": has_more,
            "next_start": start + len(records) if has_more else None,
            "release": GRAMENE_RELEASE,
            "data": records,
        }
        if extra:
            result.update(extra)
        return result

    # ---- operations --------------------------------------------------
    @staticmethod
    def _taxon_filter(taxon_id: Any) -> Any:
        """A Solr filter for an NCBI taxon id, however the caller wrote it.

        Release 70 gives each assembly its own taxon id, built as the NCBI id
        times 1000 plus an index -- Oryza sativa is 39947001, Arabidopsis
        3702001, maize 4577001 -- so an NCBI id on its own matches nothing.
        A plain NCBI id is widened to that species' whole block; an id already
        in the release's own form is used as it stands.
        """
        try:
            value = int(taxon_id)
        except (TypeError, ValueError):
            return None
        if value <= 0:
            return None
        if value >= 1_000_000:
            return f"taxon_id:{value}"
        return f"taxon_id:[{value * 1000} TO {value * 1000 + 999}]"

    def _search_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = arguments.get("query")
        if not query:
            return {"status": "error", "error": "Missing required parameter: query"}
        rows = self._rows(arguments)
        start = self._start(arguments)

        params: Dict[str, Any] = {"q": query, "rows": rows, "start": start}
        taxon_id = arguments.get("taxon_id")
        if taxon_id is not None:
            taxon_filter = self._taxon_filter(taxon_id)
            if taxon_filter is None:
                return {
                    "status": "error",
                    "error": f"taxon_id must be a positive integer, got {taxon_id!r}",
                }
            params["fq"] = taxon_filter

        data = self._get("search", params)
        if isinstance(data, dict) and data.get("status") == "error":
            return data
        response = (data or {}).get("response") if isinstance(data, dict) else None
        if not isinstance(response, dict):
            return {
                "status": "error",
                "error": "Unexpected response shape from the Gramene gene search",
            }
        docs = response.get("docs") or []
        total = response.get("numFound")
        if not isinstance(total, int):
            total = len(docs)

        # The search core carries a gene's identity but not its location or
        # cross-references; those live on the gene documents, fetched in one
        # request by id. If that second request fails, the search hits are
        # still a real answer, so they are returned with a note.
        extra = {}
        records = docs
        ids = [doc.get("id") for doc in docs if doc.get("id")]
        if ids:
            full = self._get("genes", {"idList": ",".join(ids)})
            if isinstance(full, list) and full:
                by_id = {rec.get("_id"): rec for rec in full if isinstance(rec, dict)}
                records = [by_id.get(i) or doc for i, doc in zip(ids, docs)]
            else:
                extra["note"] = (
                    "Gramene's gene documents could not be fetched for this page; "
                    "the records below are the search core's summaries, without "
                    "genomic location and cross-references."
                )
        return self._page(records, rows, start, total, extra)

    def _search_species(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Resolve plant species against the release's own genome list.

        Release 70's taxonomy collection no longer answers `q`, but it answers
        `subset=gramene` with every taxon Gramene carries (733 documents,
        ~265 KB), so the name match is done here and the exact number of
        matches is reported.
        """
        rows = self._rows(arguments)
        start = self._start(arguments)
        query = (arguments.get("query") or "").strip().lower()

        data = self._get("taxonomy", {"subset": "gramene", "rows": 5000})
        if isinstance(data, dict) and data.get("status") == "error":
            return data
        if not isinstance(data, list):
            return {
                "status": "error",
                "error": "Unexpected response shape from the Gramene taxonomy endpoint",
            }

        if query:
            matches = [
                record
                for record in data
                if isinstance(record, dict) and self._species_matches(record, query)
            ]
        else:
            matches = [record for record in data if isinstance(record, dict)]

        return self._page(matches[start : start + rows], rows, start, len(matches))

    @staticmethod
    def _species_matches(record: Dict[str, Any], query: str) -> bool:
        haystack = [str(record.get("name") or ""), str(record.get("system_name") or "")]
        haystack.extend(str(s) for s in (record.get("synonym") or []))
        return any(query in value.lower() for value in haystack)

    def _search_pathways(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search Plant Reactome pathway names in this Gramene release.

        As with taxonomy, the pathways collection no longer answers `q`, so the
        names are listed once (2,451 documents with `fl` applied) and matched
        here; the page's full documents are then fetched by id.
        """
        query = (arguments.get("query") or "").strip().lower()
        if not query:
            return {"status": "error", "error": "Missing required parameter: query"}
        rows = self._rows(arguments)
        start = self._start(arguments)

        names = self._get("pathways", {"rows": 10000, "fl": "_id,name,type"})
        if isinstance(names, dict) and names.get("status") == "error":
            return names
        if not isinstance(names, list):
            return {
                "status": "error",
                "error": "Unexpected response shape from the Gramene pathways endpoint",
            }

        matches = [
            record
            for record in names
            if isinstance(record, dict)
            and query in str(record.get("name") or "").lower()
        ]
        page = matches[start : start + rows]
        ids = [
            str(record.get("_id")) for record in page if record.get("_id") is not None
        ]
        records = page
        if ids:
            full = self._get("pathways", {"idList": ",".join(ids)})
            if isinstance(full, list) and full:
                by_id = {
                    str(rec.get("_id")): rec for rec in full if isinstance(rec, dict)
                }
                records = [by_id.get(i) or rec for i, rec in zip(ids, page)]
        return self._page(records, rows, start, len(matches))

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        handlers = {
            "search_genes": self._search_genes,
            "search_species": self._search_species,
            "search_pathways": self._search_pathways,
        }
        handler = handlers.get(self.operation)
        if handler is None:
            return {"status": "error", "error": f"Unknown operation: {self.operation}"}
        try:
            return handler(arguments)
        except Exception as exc:  # never raise out of run()
            return {"status": "error", "error": f"Unexpected error: {exc}"}
