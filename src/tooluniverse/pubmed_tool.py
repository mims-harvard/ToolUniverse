import re
import xml.etree.ElementTree as ET
from typing import Any, Dict
from .base_rest_tool import BaseRESTTool
from .http_utils import redact_url_secrets, request_with_retry
from .ncbi_eutils_tool import esearch_query_disclosure, pmid_argument
from .provider_rate_limit import enforce_provider_rate_limit
from .tool_registry import register_tool
from .utils import hoist_error


def _clean_doi(value: Any) -> str:
    """Normalize a raw DOI string: drop any display prefix and trailing dot."""
    text = str(value or "").strip()
    if text[:4].lower() == "doi:":
        text = text[4:].strip()
    return text.rstrip(".")


def _doi_from_articleids(articleids: Any) -> str:
    """Pull the DOI out of an esummary ``articleids`` list.

    This is the structured, canonical location: NCBI stores a bare
    ``{"idtype": "doi", "value": "10.x/y"}`` entry with no display prefix
    and no other identifier mixed in.
    """
    for aid in articleids or []:
        if isinstance(aid, dict) and aid.get("idtype") == "doi":
            doi = _clean_doi(aid.get("value"))
            if doi:
                return doi
    return ""


def _doi_from_elocationid(elocationid: Any) -> str:
    """Pull the DOI out of an esummary ``elocationid`` display string.

    Handles ``"doi: 10.1234/abc"`` and the mixed preprint form
    ``"pii: 2026.02.14.705936. doi: 10.64898/2026.02.14.705936"``.
    """
    text = str(elocationid or "")
    lowered = text.lower()
    if "doi:" not in lowered:
        return ""
    # Take the first token after "doi:" that contains '/' (valid DOI structure).
    doi_part = text[lowered.index("doi:") + 4 :].strip()
    for token in doi_part.split():
        if "/" in token:
            return token.rstrip(".")
    return ""


def _extract_doi(article_data: dict[str, Any]) -> str:
    """Extract the DOI from a PubMed esummary record.

    Fix-R25: the DOI used to be parsed *only* out of ``elocationid``, which
    NCBI leaves empty for essentially every record published before ~2008 --
    so ``doi``/``doi_url`` came back null for the whole older literature even
    though the DOI was sitting in ``articleids`` in the very same response
    (confirmed live for PMIDs 15720521, 17354009, 15500562, 14765742,
    14627096, 5794093). ``articleids`` is preferred over ``elocationid``
    because it is the structured field: it is populated for both old and new
    records, its value needs no parsing, and it can never be confused with the
    ``pii`` that NCBI packs into the same ``elocationid`` display string.
    ``elocationid`` is kept as a fallback for records that carry one but no
    ``doi`` articleid.
    """
    return _doi_from_articleids(
        article_data.get("articleids")
    ) or _doi_from_elocationid(article_data.get("elocationid"))


_DOI_QUERY = re.compile(
    r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/[^\s\[\]]+)", re.I
)

# The default both elink tools declare for `limit`.
_ELINK_DEFAULT_LIMIT = 20

# A PubMed field tag, hyphens and all: [Date - Publication], [Author - First].
_FIELD_TAG = re.compile(r"\[[^\[\]]*\]")


def _space_hyphens_outside_field_tags(query: str) -> str:
    """Replace hyphens with spaces, except inside a ``[field tag]``.

    Fix-R9C-1 replaces hyphens so that NCBI's term-mapping decomposes a
    hyphenated compound instead of matching it as one literal phrase, but it
    was applied to the whole query string -- and the hyphen is part of the
    name of PubMed's own date and author field tags. Measured live:

        malaria vaccine AND ("2020/01/01"[Date - Publication]
                             : "2021/12/31"[Date - Publication])   1096
        ... the same query with "[Date   Publication]"                0
        malaria vaccine AND ("2020"[Date - Entry] : "2021"[Date - Entry])  1039
        ... the same query with "[Date   Entry]"                        117

    With the tag spelled wrong PubMed does not fail: it drops the restriction
    and matches the date strings as free text, and it reports nothing
    (``errorlist.fieldsnotfound`` came back empty both times). So a caller
    using PubMed's documented date syntax -- which this tool's description
    invites -- got no results, or a different result set, with no sign why.
    """
    parts = _FIELD_TAG.split(query)
    tags = _FIELD_TAG.findall(query)
    out = [parts[0].replace("-", " ")]
    for tag, text in zip(tags, parts[1:]):
        out.append(tag)
        out.append(text.replace("-", " "))
    return "".join(out)


@register_tool("PubMedRESTTool")
class PubMedRESTTool(BaseRESTTool):
    """Generic REST tool for PubMed E-utilities (efetch, elink).

    Implements rate limiting per NCBI guidelines:
    - Without API key: 3 requests/second
    - With API key: 10 requests/second

    API key is resolved from the active request, with NCBI_API_KEY as the
    local environment fallback.
    Get your free key at: https://www.ncbi.nlm.nih.gov/account/
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)

    @property
    def default_api_key(self) -> str:
        """Resolve the NCBI API key for the active request."""
        return self.credential("NCBI_API_KEY") or ""

    def _get_param_mapping(self) -> Dict[str, str]:
        """Map PubMed E-utilities parameter names."""
        return {
            "limit": "retmax",  # limit -> retmax for E-utilities
        }

    def _enforce_rate_limit(self, api_key: str) -> None:
        """Enforce NCBI quotas independently for each user credential."""
        enforce_provider_rate_limit("ncbi", api_key, 10.0 if api_key else 3.0)

    def _build_params(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Build E-utilities parameters with special handling."""
        params = {}

        # Start with default params from config (db, dbfrom, cmd, linkname, retmode, rettype)
        for key in ["db", "dbfrom", "cmd", "linkname", "retmode", "rettype"]:
            if key in self.tool_config["fields"]:
                params[key] = self.tool_config["fields"][key]

        # Handle PMID as 'id' parameter (for efetch, elink)
        if "pmid" in args:
            params["id"] = pmid_argument(args["pmid"])

        # Handle query as 'term' parameter (for esearch)
        if "query" in args:
            # Fix-R9C-1: NCBI's automatic term-mapping treats a hyphenated
            # compound (e.g. "CYP3A5-guided") as a literal [All Fields]
            # phrase rather than decomposing it into individual words --
            # confirmed via raw E-utils curl that this silently zeroes out
            # an otherwise-matching multi-keyword AND query (0 results for
            # "CYP3A5-guided tacrolimus dosing kidney transplant" vs. 38
            # for the identical query with the hyphen replaced by a space,
            # and "COVID-19" is unaffected -- both forms return the same
            # count there, so this isn't a special-case regression risk).
            doi = _DOI_QUERY.fullmatch(args["query"].strip())
            if doi:
                # The hyphens belong to it, and without [doi] a DOI PubMed lacks
                # matches papers that share some of its digits.
                params["term"] = f"{doi[1]}[doi]"
            else:
                # "PMID 27633186" searches for the word PMID; "PMID: 27633186" does not.
                params["term"] = re.sub(
                    r"\bPMID\s+(\d{1,8})\b(?!\s*\[)",
                    r"\1[uid]",
                    _space_hyphens_outside_field_tags(args["query"]),
                    flags=re.I,
                )

        # Add API key from environment variable
        if self.default_api_key:
            params["api_key"] = self.default_api_key

        # Handle limit/max_results — accept max_results as alias for limit.
        # Use `is not None` so limit=0 is honoured (0 is falsy but valid).
        limit_val = (
            args.get("limit")
            if args.get("limit") is not None
            else args.get("max_results")
        )
        if limit_val is not None:
            params["retmax"] = max(0, int(limit_val))

        # Forward date-range parameters for esearch.
        # Fix-R16E-1: NCBI's esearch silently ignores mindate/maxdate
        # entirely unless BOTH are present -- confirmed live that
        # mindate alone (an open-ended "from this date on" range, the
        # natural way a caller would use it) returns the exact same
        # unfiltered count as no date params at all, while mindate+maxdate
        # together correctly filters. Backfill whichever bound is missing
        # with a placeholder outside PubMed's real date range so an
        # open-ended query still filters as the caller intends. Also
        # confirmed omitting datetype (even with both dates set) silently
        # changes NCBI's filter basis from publication date to Entrez
        # date, so default it to "pdat" per this tool's own documented
        # default whenever any date bound is supplied.
        for date_key in ("mindate", "maxdate", "datetype"):
            if date_key in args and args[date_key]:
                params[date_key] = args[date_key]
        if "mindate" in params or "maxdate" in params:
            params.setdefault("mindate", "1000")
            params.setdefault("maxdate", "3000")
            params.setdefault("datetype", "pdat")

        # Forward sort parameter for esearch
        # Valid values: pub_date, Author, JournalName, relevance
        # Without one, NCBI answers newest first: the landmark trial was among the
        # first 10 hits for 1 of 14 ordinary topic searches, against 13 of 14 by
        # relevance.
        if "query" in args:
            params["sort"] = args.get("sort") or "relevance"

        # Set retmode to json for elink and esearch (easier parsing)
        endpoint = self.tool_config["fields"]["endpoint"]
        if "retmode" not in params and ("elink" in endpoint or "esearch" in endpoint):
            params["retmode"] = "json"

        return params

    def _fetch_summaries(self, pmid_list: list) -> Dict[str, Any]:
        """Fetch article summaries for a list of PMIDs using esummary.

        Args:
            pmid_list: List of PubMed IDs

        Returns:
            Dict with article summaries or error
        """
        if not pmid_list:
            return {"status": "success", "data": []}

        def parse_article(pmid: str, article_data: Dict[str, Any]) -> Dict[str, Any]:
            # Extract author list. esummary returns the complete author list, so
            # the full count is always known even though only the first 5 names
            # are echoed back here (kept at 5 to bound the payload size). Report
            # `author_count` / `authors_truncated` alongside so a caller building
            # a bibliography can tell "this article really has 5 authors" apart
            # from "we cut the list short" -- otherwise the two are
            # byte-indistinguishable. Use PubMed_get_article for the full list.
            all_authors = [
                author.get("name", "") for author in article_data.get("authors", [])
            ]
            authors = all_authors[:5]  # Limit to first 5 authors

            # Extract article info
            pub_date = article_data.get("pubdate", "")
            pub_year = pub_date.split()[0] if pub_date else ""

            doi = _extract_doi(article_data) or None

            journal = article_data.get(
                "fulljournalname", article_data.get("source", "")
            )
            journal = journal or None

            # Check for PMC ID
            pmcid = ""
            for aid in article_data.get("articleids", []):
                if aid.get("idtype") == "pmc":
                    raw_val = aid["value"]
                    # NCBI esummary returns PMC IDs already prefixed (e.g. "PMC12948714").
                    # Avoid double-prefixing to "PMCPMC12948714".
                    pmcid = raw_val if raw_val.startswith("PMC") else f"PMC{raw_val}"
                    break
            pmcid = pmcid or None

            return {
                "pmid": pmid,
                "title": article_data.get("title", ""),
                "authors": authors,
                "author_count": len(all_authors),
                "authors_truncated": len(all_authors) > 5,
                "journal": journal,
                "pub_date": pub_date,
                "pub_year": pub_year,
                "doi": doi,
                "pmcid": pmcid,
                "article_type": ", ".join(article_data.get("pubtype", [])),
                # `url` is the one link here. The DOI and PMC links used to be
                # sent as well, each an f-string over an id in this same row
                # (`doi`, `pmcid`); together they were 17.0% of a 200-row
                # answer. Their templates are in the tool descriptions.
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            }

        try:
            api_key = self.default_api_key
            base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
            summary_url = f"{base}/esummary.fcgi"

            articles = []
            failed_pmids = []
            warnings = []

            # Batch fetch first, then isolate failures.
            chunk_size = 100
            for chunk_start in range(0, len(pmid_list), chunk_size):
                chunk = pmid_list[chunk_start : chunk_start + chunk_size]
                self._enforce_rate_limit(api_key)
                params = {
                    "db": "pubmed",
                    "id": ",".join(chunk),
                    "retmode": "json",
                }
                if api_key:
                    params["api_key"] = api_key

                response = request_with_retry(
                    self.session,
                    "GET",
                    summary_url,
                    params=params,
                    timeout=self.timeout,
                    max_attempts=3,
                )

                if response.status_code != 200:
                    warnings.append(
                        f"Batch summary fetch failed (HTTP {response.status_code}) for {len(chunk)} PMIDs"
                    )
                    failed_pmids.extend(chunk)
                    continue

                try:
                    data = response.json()
                except ValueError:
                    warnings.append(
                        f"Batch summary fetch returned invalid JSON for {len(chunk)} PMIDs"
                    )
                    failed_pmids.extend(chunk)
                    continue

                if "error" in data:
                    warnings.append(
                        f"NCBI API error on batch summary fetch: {data.get('error')}"
                    )
                    failed_pmids.extend(chunk)
                    continue

                result = data.get("result", {})
                for pmid in chunk:
                    article_data = result.get(pmid)
                    if article_data:
                        articles.append(parse_article(pmid, article_data))
                    else:
                        failed_pmids.append(pmid)

            # Retry failures one-by-one to isolate transient per-ID issues.
            retry_failed_pmids = []
            for pmid in failed_pmids:
                self._enforce_rate_limit(api_key)
                params = {"db": "pubmed", "id": pmid, "retmode": "json"}
                if api_key:
                    params["api_key"] = api_key

                try:
                    response = request_with_retry(
                        self.session,
                        "GET",
                        summary_url,
                        params=params,
                        timeout=self.timeout,
                        max_attempts=2,
                    )
                except Exception as error:
                    retry_failed_pmids.append((pmid, str(error)))
                    continue

                if response.status_code != 200:
                    retry_failed_pmids.append((pmid, f"HTTP {response.status_code}"))
                    continue

                try:
                    data = response.json()
                    article_data = data.get("result", {}).get(pmid)
                    if article_data:
                        articles.append(parse_article(pmid, article_data))
                    else:
                        retry_failed_pmids.append((pmid, "summary missing for PMID"))
                except Exception as error:
                    retry_failed_pmids.append((pmid, str(error)))

            if retry_failed_pmids:
                warnings.append(
                    f"Failed to fetch summaries for {len(retry_failed_pmids)} PMIDs after per-ID retry"
                )

            if not articles:
                error_msg = (
                    warnings[0] if warnings else "Failed to fetch article summaries"
                )
                return {"status": "error", "error": error_msg}

            result = {"status": "success", "data": articles}
            if warnings:
                result["warning"] = "; ".join(warnings)
            return result

        except Exception as e:
            return {
                "status": "error",
                "error": f"Failed to fetch article summaries: {str(e)}",
            }

    def _parse_efetch_xml(self, response) -> Dict[str, Any]:
        """Parse PubMed efetch XML into structured article data."""
        try:
            root = ET.fromstring(response.text)
        except ET.ParseError:
            return {
                "status": "success",
                "data": response.text,
                "url": redact_url_secrets(response.url),
            }

        def _text(el, path, default=""):
            found = el.find(path) if el is not None else None
            return found.text if found is not None and found.text else default

        def _itertext(el, path):
            found = el.find(path) if el is not None else None
            return "".join(found.itertext()) if found is not None else ""

        def _parse_article(article_el):
            cit = article_el.find("MedlineCitation")
            art = cit.find("Article") if cit is not None else None
            if cit is None or art is None:
                return None

            pmid = _text(cit, "PMID")
            title = _itertext(art, "ArticleTitle")

            # Abstract: join labeled sections
            abstract_parts = []
            for at in art.findall("Abstract/AbstractText") or []:
                label, text = at.get("Label", ""), "".join(at.itertext()).strip()
                if text:
                    abstract_parts.append(f"{label}: {text}" if label else text)
            abstract = " ".join(abstract_parts)

            # Complete author list, including consortium/collective authors.
            # Each affiliation is given once: some journals repeat a block that
            # names every author's institution for each of its authors.
            authors = []
            affiliations = []
            # MEDLINE truncated long author lists for older records and marks
            # those with AuthorList CompleteYN="N". Disclose it the same way the
            # esummary path discloses its own cut (`authors_truncated`), so a
            # caller can tell "the paper has this many authors" apart from "the
            # record stops here" -- verified live for PMID 9566217, whose 25
            # listed names are not all of them.
            author_list_el = art.find("AuthorList")
            authors_truncated = (
                author_list_el is not None and author_list_el.get("CompleteYN") == "N"
            )
            for au in art.findall("AuthorList/Author") or []:
                last, fore = au.findtext("LastName", ""), au.findtext("ForeName", "")
                collective = au.findtext("CollectiveName", "")
                name = (f"{last} {fore}".strip() if last else fore) or collective
                if not name:
                    continue
                entry = {"name": name}
                numbers = []
                for aff in au.findall("AffiliationInfo/Affiliation"):
                    text = "".join(aff.itertext()).strip()
                    if not text:
                        continue
                    if text not in affiliations:
                        affiliations.append(text)
                    numbers.append(affiliations.index(text) + 1)
                if numbers:
                    entry["affiliation_numbers"] = numbers
                authors.append(entry)

            journal_el = art.find("Journal")
            journal = _text(journal_el, "Title") or _text(journal_el, "ISOAbbreviation")

            # Fix-R25: same root cause as the esummary path -- older records
            # (verified live for PMID 15720521) carry no <ELocationID> at all
            # while still listing the DOI in <PubmedData><ArticleIdList>.
            # Unlike esummary's free-text `elocationid`, the XML ELocationID is
            # explicitly typed (EIdType="doi") and needs no parsing, so it stays
            # the primary source here and ArticleIdList is added as a fallback.
            doi = _clean_doi(
                next(
                    (
                        eid.text
                        for eid in art.findall("ELocationID")
                        if eid.get("EIdType") == "doi" and eid.text
                    ),
                    "",
                )
            ) or _clean_doi(
                next(
                    (
                        aid.text
                        for aid in article_el.findall(".//ArticleIdList/ArticleId")
                        if aid.get("IdType") == "doi" and aid.text
                    ),
                    "",
                )
            )

            pd = art.find(".//PubDate")
            pub_year = _text(pd, "Year")
            pub_date = " ".join(
                filter(None, [pub_year, _text(pd, "Month"), _text(pd, "Day")])
            )

            mesh = [
                d.text
                for d in cit.findall("MeshHeadingList/MeshHeading/DescriptorName")
                if d.text
            ]
            pub_types = [pt.text for pt in art.findall(".//PublicationType") if pt.text]

            return {
                "pmid": pmid,
                "title": title,
                "abstract": abstract or None,
                "authors": authors,
                "author_count": len(authors),
                "authors_truncated": authors_truncated,
                "affiliations": [
                    {"number": number, "name": name}
                    for number, name in enumerate(affiliations, 1)
                ],
                "journal": journal or None,
                "pub_date": pub_date,
                "pub_year": pub_year,
                "doi": doi or None,
                "doi_url": f"https://doi.org/{doi}" if doi else None,
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "mesh_terms": mesh or None,
                "publication_types": pub_types or None,
            }

        articles = [
            a
            for a in (_parse_article(el) for el in root.findall(".//PubmedArticle"))
            if a
        ]
        data = articles[0] if len(articles) == 1 else articles
        result = {
            "status": "success",
            "data": data,
            "url": redact_url_secrets(response.url),
        }
        if len(articles) != 1:
            result["count"] = len(articles)
        return result

    @staticmethod
    def _search_warning_metadata(esearch_result: dict) -> dict:
        """Surface NCBI's own report that it did not run the query as asked.

        Fix-54A-1: this parsing was PubMed-only, but every eutils database
        behaves identically -- measured across fourteen of them -- and twelve
        other modules here parse esearch responses without reading either
        disclosure container. The logic now lives in one place,
        :func:`~tooluniverse.ncbi_eutils_tool.esearch_query_disclosure`, which
        carries the measurements; this method stays as PubMed's entry point.

        The sweep is NOT complete. Six modules were wired (medgen, sra,
        ncbi_sra, ncbi_nucleotide, epigenomics' four GEO searches, and this
        one). Still unwired, all confirmed to parse ``esearchresult`` and build
        their own payload, all with a measured database in that table:
        ``clinvar_tool``, ``dbsnp_tool``, ``pmc_tool``, ``geo_tool``,
        ``unified_guideline_tools``, ``clinical_society_tools`` and
        ``icite_tool``. ``pmc_tool`` and ``icite_tool`` return a bare list with
        nowhere to put the disclosure, so wiring them is a response-shape
        change rather than an additive one.

        Note this method splats its result flat into ``metadata`` while the six
        new sites nest it under a ``query_disclosure`` key. One helper, two
        shapes; unifying them would change PubMed's published response.
        """
        return esearch_query_disclosure(esearch_result, source="PubMed")

    def _fetch_abstracts(self, pmid_list: list[str]) -> Dict[str, str]:
        """Best-effort abstract fetch via efetch XML for a list of PMIDs."""
        pmids = [str(p).strip() for p in (pmid_list or []) if str(p).strip()]
        if not pmids:
            return {}

        api_key = self.default_api_key
        base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
        url = f"{base}/efetch.fcgi"

        # Batch efetch; keep payload bounded.
        self._enforce_rate_limit(api_key)
        params: Dict[str, Any] = {
            "db": "pubmed",
            "id": ",".join(pmids[:200]),
            "retmode": "xml",
        }
        if api_key:
            params["api_key"] = api_key

        resp = request_with_retry(
            self.session,
            "GET",
            url,
            params=params,
            timeout=self.timeout,
            max_attempts=3,
        )
        if resp.status_code != 200:
            return {}

        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError:
            return {}

        abstracts: Dict[str, str] = {}
        for pubmed_article in root.findall(".//PubmedArticle"):
            pmid_el = pubmed_article.find(".//MedlineCitation/PMID")
            pmid = (pmid_el.text or "").strip() if pmid_el is not None else ""
            if not pmid:
                continue
            parts: list[str] = []
            for at in pubmed_article.findall(
                ".//MedlineCitation/Article/Abstract/AbstractText"
            ):
                # PubMed AbstractText often contains inline tags (e.g. <i/>).
                # Using itertext() avoids truncating at the first child element.
                text = " ".join("".join(at.itertext()).split())
                if text:
                    parts.append(text)
            if parts:
                abstracts[pmid] = "\n".join(parts)
        return abstracts

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        PubMed E-utilities need special handling for direct endpoint URLs.
        Enforces NCBI rate limits to prevent API errors.
        """
        url = None
        if "pmid" in arguments:
            try:
                pmid_argument(arguments["pmid"])
            except ValueError as error:
                return {"status": "error", "error": str(error), "parameter": "pmid"}
        try:
            # Enforce rate limiting before making request
            api_key = self.default_api_key
            self._enforce_rate_limit(api_key)

            endpoint = self.tool_config["fields"]["endpoint"]
            params = self._build_params(arguments)

            response = request_with_retry(
                self.session,
                "GET",
                endpoint,
                params=params,
                timeout=self.timeout,
                max_attempts=3,
            )

            if response.status_code != 200:
                return {
                    "status": "error",
                    "error": "PubMed API error",
                    "url": redact_url_secrets(response.url),
                    "status_code": response.status_code,
                    "detail": redact_url_secrets((response.text or "")[:500]),
                }

            # Try JSON first (elink, esearch)
            try:
                data = response.json()

                # Check for API errors in response
                if "ERROR" in data:
                    error_msg = data.get("ERROR", "Unknown API error")
                    return hoist_error(
                        f"NCBI API error: {error_msg[:200]}",
                        url=redact_url_secrets(response.url),
                    )

                # For esearch responses, extract ID list and fetch summaries
                if "esearchresult" in data:
                    esearch_result = data.get("esearchresult", {})
                    id_list = esearch_result.get("idlist", [])

                    # If this is a search request (has 'query' in arguments),
                    # fetch article summaries and return the standard envelope.
                    if "query" in arguments:
                        # NCBI reports quoted phrases it could not match; that
                        # report must reach the caller or the answer looks like
                        # it came from the query they actually submitted.
                        search_warnings = self._search_warning_metadata(esearch_result)

                        # A search that matched nothing must still return the
                        # same {status, data, metadata} envelope as a search
                        # that matched — otherwise zero-hit queries fall through
                        # to the bare-id-list path below and consumers that read
                        # result["status"] hit a KeyError.
                        if not id_list:
                            return {
                                "status": "success",
                                "data": [],
                                "metadata": {
                                    "count": 0,
                                    "total": int(esearch_result.get("count", 0)),
                                    "query": arguments.get("query"),
                                    "source": "PubMed",
                                    **search_warnings,
                                },
                            }

                        summary_result = self._fetch_summaries(id_list)

                        if summary_result["status"] == "error":
                            # Preserve stable return type: always return a list of
                            # article-shaped objects. If summaries fail entirely,
                            # return minimal stubs with PMID + URL so downstream
                            # agents can still act on the result.
                            import logging

                            _logger = logging.getLogger(__name__)
                            _logger.warning(
                                f"Failed to fetch article summaries: "
                                f"{summary_result.get('error')}"
                            )
                            limit = arguments.get("limit")
                            try:
                                limit = int(limit) if limit is not None else None
                            except (TypeError, ValueError):
                                limit = None

                            stub_items = [
                                {
                                    "pmid": str(pmid),
                                    "title": None,
                                    "authors": [],
                                    "journal": None,
                                    "pub_date": None,
                                    "pub_year": None,
                                    "doi": None,
                                    "pmcid": None,
                                    "article_type": None,
                                    "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                                    "partial": True,
                                    "warning": summary_result.get(
                                        "error", "Failed to fetch summaries"
                                    ),
                                }
                                for pmid in id_list
                            ]
                            return stub_items[:limit] if limit else stub_items

                        articles = summary_result["data"]
                        warning = summary_result.get("warning")
                        if warning:
                            for a in articles:
                                if isinstance(a, dict):
                                    a["partial"] = True
                                    a["warning"] = warning

                        include_abstract = bool(
                            arguments.get("include_abstract", False)
                        )
                        if include_abstract and articles:
                            pmids = [
                                str(a.get("pmid")).strip()
                                for a in articles
                                if isinstance(a, dict) and a.get("pmid")
                            ]
                            abstract_map = self._fetch_abstracts(pmids)
                            if abstract_map:
                                for a in articles:
                                    if not isinstance(a, dict):
                                        continue
                                    pmid = str(a.get("pmid") or "").strip()
                                    if pmid and abstract_map.get(pmid):
                                        a["abstract"] = abstract_map.get(pmid)
                                        a["abstract_source"] = "PubMed"
                            else:
                                for a in articles:
                                    if isinstance(a, dict) and "abstract" not in a:
                                        a["abstract"] = None
                                        a["abstract_source"] = None

                        return {
                            "status": "success",
                            "data": articles,
                            "metadata": {
                                "count": len(articles),
                                "total": int(
                                    esearch_result.get("count", len(articles))
                                ),
                                "query": arguments.get("query"),
                                "source": "PubMed",
                                **search_warnings,
                            },
                        }

                    # Return just IDs for non-search requests (as list)
                    return id_list

                # For elink responses with LinkOut URLs (llinks command)
                if "linksets" in data:
                    linksets = data.get("linksets", [])
                    # Check for empty linksets with errors
                    if not linksets or (linksets and len(linksets) == 0):
                        return {
                            "status": "success",
                            "data": [],
                            "count": 0,
                            "url": redact_url_secrets(response.url),
                        }

                    if linksets and len(linksets) > 0:
                        linkset = linksets[0]
                        # Extract linked IDs
                        if "linksetdbs" in linkset:
                            linksetdbs = linkset.get("linksetdbs", [])
                            if linksetdbs and len(linksetdbs) > 0:
                                links = linksetdbs[0].get("links", [])
                                # elink ignores retmax: it returns every link
                                # there is -- measured live, PMID 25741868 came
                                # back with 20,108 pubmed_pubmed_citedin links
                                # for a request that asked for 20. With no
                                # `limit` the tool used to keep all of them and
                                # then fetch an esummary for each, 202
                                # rate-limited batches for that one call, while
                                # both tools declare "default: 20". Apply the
                                # declared default, and report how many links
                                # there were either way so the cut is visible.
                                total_available = len(links)
                                try:
                                    limit = (
                                        int(arguments.get("limit"))
                                        if arguments.get("limit") is not None
                                        else _ELINK_DEFAULT_LIMIT
                                    )
                                except (TypeError, ValueError):
                                    limit = _ELINK_DEFAULT_LIMIT
                                if limit is not None and limit >= 0:
                                    links = links[:limit]

                                # Enrich with article metadata
                                pmids = [
                                    str(lk["id"] if isinstance(lk, dict) else lk)
                                    for lk in links
                                ]
                                scores = {
                                    str(lk["id"]): lk.get("score")
                                    for lk in links
                                    if isinstance(lk, dict)
                                }
                                summary = self._fetch_summaries(pmids)
                                if summary.get("status") == "success" and summary.get(
                                    "data"
                                ):
                                    for item in summary["data"]:
                                        score = (
                                            scores.get(str(item.get("pmid", "")))
                                            if isinstance(item, dict)
                                            else None
                                        )
                                        if score is not None:
                                            item["relevance_score"] = score
                                    links = summary["data"]
                                result = {
                                    "status": "success",
                                    "data": links,
                                    "count": len(links),
                                    "total_available": total_available,
                                    "returned": len(links),
                                    "limit": limit,
                                    "has_more": len(links) < total_available,
                                    "url": redact_url_secrets(response.url),
                                }
                                if len(links) < total_available:
                                    result["truncation_note"] = (
                                        f"PubMed lists {total_available} linked "
                                        f"articles; the first {len(links)} are "
                                        "returned, ordered as PubMed returns "
                                        "them. Raise `limit` for more -- every "
                                        "additional 100 costs one more NCBI "
                                        "summary request."
                                    )
                                return result
                        # Extract LinkOut URLs (idurllist)
                        elif "idurllist" in linkset:
                            return {
                                "status": "success",
                                "data": linkset.get("idurllist", {}),
                                "url": redact_url_secrets(response.url),
                            }
                        else:
                            # Linkset exists but no linksetdbs or idurllist = no results
                            return {
                                "status": "success",
                                "data": [],
                                "count": 0,
                                "url": redact_url_secrets(response.url),
                            }

                # For elink responses with LinkOut URLs (llinks returns direct idurllist)
                if "idurllist" in data:
                    return {
                        "status": "success",
                        "data": data.get("idurllist", []),
                        "url": redact_url_secrets(response.url),
                    }

                return {
                    "status": "success",
                    "data": data,
                    "url": redact_url_secrets(response.url),
                }
            except Exception:
                # For XML responses (efetch), parse into structured data
                return self._parse_efetch_xml(response)

        except Exception as e:
            return {
                "status": "error",
                "error": redact_url_secrets(f"PubMed API error: {str(e)}"),
                "url": url,
            }
