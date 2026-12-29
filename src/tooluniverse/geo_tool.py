"""
GEO Database REST API Tool

This tool provides access to gene expression data from the GEO database.
GEO is a public repository that archives and freely distributes microarray,
next-generation sequencing, and other forms of high-throughput functional
genomics data.
"""

import re
import requests
from typing import Dict, Any, List
from .base_tool import request_url
from .ncbi_eutils_tool import NCBIEUtilsTool
from .species_forms import ENTREZ, species_params
from .tool_registry import register_tool

# Base of the NCBI GEO FTP-over-HTTPS supplementary file tree.
GEO_FTP_BASE = "https://ftp.ncbi.nlm.nih.gov/geo"

# One row of an NCBI FTP-over-HTTPS directory listing: the link, then the
# plain text that follows it ("2020-05-06 21:44  1.8M") before the next tag.
_LISTING_ENTRY = re.compile(r'<a href="([^"]+)"[^>]*>[^<]*</a>([^<\n]*)')
_LISTING_TAIL = re.compile(
    r"^\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\s+([\d.]+[KMGTP]?|-)\s*$"
)

# GEO numbers its records by type: GSE1000 is 200001000, GPL570 is 100000570.
_ACCESSION = re.compile(r"(GDS|GPL|GSE|GSM)(\d+)", re.IGNORECASE)
_UID_OFFSET = {"gds": 0, "gpl": 100_000_000, "gse": 200_000_000, "gsm": 300_000_000}


@register_tool("GEORESTTool")
class GEORESTTool(NCBIEUtilsTool):
    """
    GEO Database REST API tool with rate limiting.
    Generic wrapper for GEO API endpoints defined in expression_tools.json.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        fields = tool_config.get("fields", {})
        parameter = tool_config.get("parameter", {})

        self.endpoint_template: str = fields.get("endpoint", "/esearch.fcgi")
        self.required: List[str] = parameter.get("required", [])
        self.output_format: str = fields.get("return_format", "JSON")
        # Optional discriminator: when "supplementary_files", run() lists the
        # downloadable supplementary/raw files from the GEO FTP tree instead of
        # calling E-utilities.
        self.mode: str = fields.get("mode", "")

    def _build_url(self, arguments: Dict[str, Any]) -> str | Dict[str, Any]:
        """Build URL for GEO API request."""
        url_path = self.endpoint_template
        return self.base_url + url_path

    @staticmethod
    def _dataset_type_clause(arguments: Dict[str, Any]) -> str:
        """Restrict db=gds searches to actual datasets, not samples/platforms."""
        record_type = arguments.get("record_type", "both")
        if record_type == "series":
            return "gse[ETYP]"
        if record_type == "curated_dataset":
            return "gds[ETYP]"
        return "(gse[ETYP] OR gds[ETYP])"

    def _build_params(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Build parameters for GEO API request."""
        params = {
            "db": "gds",
            "retmode": "json",
            "retmax": arguments.get("limit", 50),
            "retstart": arguments.get("offset", 0),
        }

        # db=gds also indexes GSM samples and GPL platforms. This tool promises
        # datasets, so apply an upstream entry-type filter rather than fetching
        # a mixed page and dropping non-datasets client-side (which would make
        # count and pagination incorrect).
        query_parts = [self._dataset_type_clause(arguments)]
        if "query" in arguments:
            query_parts.append(arguments["query"])

        if "organism" in arguments:
            organism = arguments["organism"]
            if organism.lower() == "homo sapiens":
                query_parts.append("Homo sapiens[organism]")
            elif organism.lower() == "mus musculus":
                query_parts.append("Mus musculus[organism]")
            else:
                query_parts.append(f'"{organism}"[organism]')

        if "study_type" in arguments:
            study_type = arguments["study_type"]
            query_parts.append(f'"{study_type}"[study_type]')

        if "platform" in arguments:
            platform = arguments["platform"]
            query_parts.append(f'"{platform}"[platform]')

        if "date_range" in arguments:
            date_range = arguments["date_range"]
            if ":" in date_range:
                start_year, end_year = date_range.split(":")
                query_parts.append(f'"{start_year}"[PDAT] : "{end_year}"[PDAT]')

        if query_parts:
            params["term"] = " AND ".join(query_parts)

        if "sort" in arguments:
            sort = arguments["sort"]
            if sort == "date":
                params["sort"] = "relevance"
            elif sort == "title":
                params["sort"] = "title"
            else:
                params["sort"] = "relevance"

        return params

    def _detect_database(self, dataset_id: str) -> str:
        """
        Return the appropriate NCBI GEO database name.

        For NCBI E-utilities, GEO records (GDS, GSE, GSM, GPL) are all accessed
        through the single `gds` database. The accession prefix (GDS/GSE/GSM)
        is used in the search term, not as the database name.
        """
        return "gds"

    def _accession_to_uid(self, dataset_id: str, db: str) -> Dict[str, Any]:
        """The numeric UID of an accession (GSE/GDS/GSM/GPL), looked up in GEO.

        ``GSM48681[ACCN]`` finds every record that holds the sample, its series
        GSE2553 first, and a platform finds the series measured on it. The record
        asked for is the one of its own type with its own number.
        """
        form = _ACCESSION.fullmatch(dataset_id.strip())
        if not form:
            return {
                "status": "error",
                "error": (
                    f"'{dataset_id}' is not a GEO accession: pass GDS, GSE, GSM or "
                    "GPL and a number, e.g. GSE1000."
                ),
            }
        kind = form[1].lower()
        uid = str(_UID_OFFSET[kind] + int(form[2]))
        result = self._make_request(
            "/esearch.fcgi",
            {
                "db": db,
                "term": f"{form[0]}[ACCN] AND {kind}[ETYP]",
                "retmode": "json",
                "retmax": 100,
            },
        )
        if result.get("status") != "success":
            return result
        found = (result.get("data") or {}).get("esearchresult", {}).get("idlist") or []
        if uid not in found:
            return {
                "status": "error",
                "error": f"GEO has no record with the accession {form[0].upper()}.",
            }
        return {"status": "success", "uid": uid}

    @species_params(organism=ENTREZ)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the tool with given arguments."""
        # Validate required parameters
        for param in self.required:
            if param not in arguments:
                return {
                    "status": "error",
                    "error": f"Missing required parameter: {param}",
                }

        if self.mode == "supplementary_files":
            return self._list_supplementary_files(arguments)

        if self.endpoint_template == "/esearch.fcgi":
            limit = arguments.get("limit", 50)
            offset = arguments.get("offset", 0)
            record_type = arguments.get("record_type", "both")
            if (
                isinstance(limit, bool)
                or not isinstance(limit, int)
                or not 1 <= limit <= 500
            ):
                return {
                    "status": "error",
                    "error": "limit must be an integer between 1 and 500",
                    "parameter": "limit",
                }
            if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
                return {
                    "status": "error",
                    "error": "offset must be a non-negative integer",
                    "parameter": "offset",
                }
            if record_type not in {"series", "curated_dataset", "both"}:
                return {
                    "status": "error",
                    "error": (
                        "record_type must be 'series', 'curated_dataset', or 'both'"
                    ),
                    "parameter": "record_type",
                }

        # Set endpoint for the base class
        self.endpoint = self.endpoint_template
        params = self._build_params(arguments)

        # Use the parent class's _make_request with rate limiting
        result = self._make_request(self.endpoint, params)
        if (
            result.get("status") == "success"
            and self.endpoint_template == "/esearch.fcgi"
        ):
            data = result.get("data", {})
            esearch = data.get("esearchresult", {}) if isinstance(data, dict) else {}
            ids = esearch.get("idlist", []) if isinstance(esearch, dict) else []
            total = int(esearch.get("count", 0)) if isinstance(esearch, dict) else 0
            offset = arguments.get("offset", 0)
            returned = len(ids)
            has_more = offset + returned < total
            result["metadata"] = {
                "total_results": total,
                "returned": returned,
                "offset": offset,
                "limit": arguments.get("limit", 50),
                "record_type": arguments.get("record_type", "both"),
                "has_more": has_more,
                "next_offset": offset + returned if returned and has_more else None,
                "truncated": has_more,
            }
        return result

    @staticmethod
    def _geo_bucket(accession: str) -> str:
        """Derive the GEO FTP bucket directory for a GSE/GSM accession.

        The bucket replaces the last three digits of the numeric part with
        'nnn'; accessions with three or fewer digits live in the bare bucket.
        e.g. GSE42657 -> GSE42nnn, GSE1000 -> GSE1nnn, GSE100 -> GSEnnn,
        GSM1045442 -> GSM1045nnn.
        """
        prefix = accession[:3]
        num = accession[3:]
        head = num[:-3] if len(num) > 3 else ""
        return f"{prefix}{head}nnn"

    def _list_supplementary_files(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List downloadable supplementary/raw files for a GEO Series/Sample.

        Most Series (GSE*) expose a structured filelist.txt TSV (Archive/File,
        Name, Time, Size, Type), but a third of them do not (measured over 15
        Series on 2026-12-29: GSE68086, GSE75748, GSE103322, GSE121212 and
        GSE131907 answer HTTP 404 for filelist.txt while their suppl/ directory
        lists 1 to 6 downloadable files). Those answered "No supplementary
        filelist found ... (HTTP 404)" as an error, so files that exist were
        reported as absent. The suppl/ directory listing -- the route Samples
        (GSM*, which never have a filelist.txt) already used -- is read instead.
        """
        try:
            accession = str(arguments.get("accession", "")).strip().upper()
            if not accession:
                return {
                    "status": "error",
                    "error": "Missing required parameter: accession",
                }

            if accession.startswith("GSE"):
                kind, subdir = "series", "series"
            elif accession.startswith("GSM"):
                kind, subdir = "sample", "samples"
            else:
                return {
                    "status": "error",
                    "error": "accession must be a GEO Series (GSE...) or Sample (GSM...)",
                }

            bucket = self._geo_bucket(accession)
            base = f"{GEO_FTP_BASE}/{subdir}/{bucket}/{accession}/suppl"

            if kind == "series":
                listed = self._parse_filelist(accession, base)
                if listed is not None:
                    return listed
                fallback = self._parse_suppl_dir(accession, base)
                if fallback.get("status") == "success":
                    fallback["data"]["note"] = (
                        f"{accession} has no suppl/filelist.txt, so these files "
                        "were read from the suppl/ directory listing. That "
                        "listing has no Archive/File column and reports each "
                        "size rounded to the two figures it displays (e.g. "
                        "'1.8M'), not an exact byte count."
                    )
                elif fallback.get("status") == "error":
                    fallback["error"] = (
                        f"No supplementary files found for {accession}: neither "
                        f"{base}/filelist.txt nor the {base}/ directory listing "
                        "is served (HTTP 404)."
                    )
                return fallback
            return self._parse_suppl_dir(accession, base)

        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"GEO FTP request timed out after {self.timeout} seconds",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to GEO FTP server",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Failed to list supplementary files: {str(e)}",
            }

    def _parse_filelist(self, accession: str, base: str):
        """Parse a Series filelist.txt TSV into structured file records.

        Returns None when the Series has no filelist.txt, so the caller can
        read the suppl/ directory listing instead.
        """
        url = f"{base}/filelist.txt"
        resp = requests.get(url, timeout=self.timeout)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()

        files = []
        for line in resp.text.splitlines():
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 5:
                continue
            kind, name, time_str, size, ftype = parts[:5]
            try:
                size_val: Any = int(size)
            except (ValueError, TypeError):
                size_val = size
            files.append(
                {
                    "kind": kind,
                    "name": name,
                    "modified": time_str,
                    "size": size_val,
                    "type": ftype,
                    "download_url": f"{base}/{name}",
                }
            )

        return {
            "status": "success",
            "data": {
                "accession": accession,
                "suppl_url": base + "/",
                "files": files,
                "file_count": len(files),
            },
            "metadata": {
                "source": "NCBI GEO FTP",
                "query": accession,
                "endpoint": "supplementary_files",
            },
        }

    def _parse_suppl_dir(self, accession: str, base: str) -> Dict[str, Any]:
        """Parse a Sample suppl/ directory HTML listing into file records."""
        url = base + "/"
        resp = requests.get(url, timeout=self.timeout)
        if resp.status_code == 404:
            return {
                "status": "error",
                "error": f"No supplementary directory found for {accession} (HTTP 404)",
                "url": url,
            }
        resp.raise_for_status()

        files = []
        seen = set()
        for href, tail in _LISTING_ENTRY.findall(resp.text):
            # Skip parent links, absolute paths, and external policy links.
            if href.startswith("/") or href.startswith("http") or href.startswith("?"):
                continue
            if href in ("../",) or href.endswith("/"):
                continue
            if href in seen:
                continue
            seen.add(href)
            record = {
                "kind": "File",
                "name": href,
                "download_url": f"{base}/{href}",
            }
            # The listing prints each file's date and size next to its link
            # ("2020-05-06 21:44  1.8M"); both were dropped, leaving the caller
            # with a bare file name although the directory states the size.
            matched = _LISTING_TAIL.match(tail)
            if matched:
                record["modified"] = matched.group(1)
                if matched.group(2) != "-":
                    record["size"] = matched.group(2)
            files.append(record)

        return {
            "status": "success",
            "data": {
                "accession": accession,
                "suppl_url": url,
                "files": files,
                "file_count": len(files),
            },
            "metadata": {
                "source": "NCBI GEO FTP",
                "query": accession,
                "endpoint": "supplementary_files",
            },
        }


@register_tool("GEOSearchDatasets")
class GEOSearchDatasets(GEORESTTool):
    """Search GEO datasets by various criteria."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint_template = "/esearch.fcgi"

    def _build_params(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Build parameters for GEO dataset search."""
        params = {
            "db": "gds",
            "retmode": "json",
            "retmax": arguments.get("limit", 50),
            "retstart": arguments.get("offset", 0),
        }

        # Keep the count/offset space restricted to real GEO datasets.
        query_parts = [self._dataset_type_clause(arguments)]
        if "query" in arguments:
            query_parts.append(arguments["query"])

        if "organism" in arguments:
            organism = arguments["organism"]
            query_parts.append(f'"{organism}"[organism]')

        if "study_type" in arguments:
            study_type = arguments["study_type"]
            query_parts.append(f'"{study_type}"[study_type]')

        if "platform" in arguments:
            platform = arguments["platform"]
            query_parts.append(f'"{platform}"[platform]')

        if query_parts:
            params["term"] = " AND ".join(query_parts)

        return params


@register_tool("GEOGetDatasetInfo")
class GEOGetDatasetInfo(GEORESTTool):
    """Get detailed information about a specific GEO dataset."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint_template = "/esummary.fcgi"

    def _build_params(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Build parameters for GEO dataset info retrieval."""
        dataset_id = arguments.get("dataset_id", "")
        if not dataset_id:
            return {"status": "error", "error": "dataset_id is required"}

        # Detect database type
        db = self._detect_database(dataset_id)

        # Check if dataset_id is already a numeric UID
        if dataset_id.isdigit():
            return {"db": db, "id": dataset_id, "retmode": "json"}

        # For accession numbers, we need to convert to UID first
        # This will be handled in the run method
        return {"db": db, "id": dataset_id, "retmode": "json"}

    @species_params(organism=ENTREZ)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the tool with given arguments."""
        # Validate required parameters
        for param in self.required:
            if param not in arguments:
                return {
                    "status": "error",
                    "error": f"Missing required parameter: {param}",
                }

        dataset_id = arguments.get("dataset_id", "")
        if not dataset_id:
            return {"status": "error", "error": "dataset_id is required"}

        # Detect database type
        db = self._detect_database(dataset_id)

        # Check if dataset_id is already a numeric UID
        if dataset_id.isdigit():
            # Direct UID, use esummary directly
            self.endpoint = self.endpoint_template
            params = {"db": db, "id": dataset_id, "retmode": "json"}
            return self._make_request(self.endpoint, params)

        # For accession numbers, first convert to UID using esearch
        search_result = self._accession_to_uid(dataset_id, db)

        if search_result.get("status") != "success":
            return search_result

        uid = search_result["uid"]

        # Now use esummary with the UID
        self.endpoint = self.endpoint_template
        params = {"db": db, "id": uid, "retmode": "json"}
        return self._make_request(self.endpoint, params)


@register_tool("GEOGetSampleInfo")
class GEOGetSampleInfo(GEORESTTool):
    """The individual samples (GSM records) of a GEO Series, DataSet or Sample.

    This tool used to be a byte-for-byte copy of ``GEOGetDatasetInfo``: both
    ran ``esummary`` on the accession and returned the *series* record, so a
    caller asking for "sample characteristics and experimental conditions"
    received one dataset summary and no sample at all, reported as a success.
    The per-sample fields the description promises -- source, organism,
    ``characteristics_chN``, molecule, protocols, platform -- live only in the
    SOFT records served by GEO's accession display, which is what is read here.
    """

    #: GEO's accession display. ``targ=gsm&form=text&view=brief`` returns every
    #: sample of a Series as a SOFT record in ONE request; ``targ=self`` on a
    #: GSM returns that one sample.
    ACC_CGI = "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi"

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint_template = "/esummary.fcgi"

    def _build_params(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Build the esummary parameters used to resolve the asked-for record."""
        dataset_id = str(arguments.get("dataset_id", "")).strip()
        if not dataset_id:
            return {"status": "error", "error": "dataset_id is required"}
        return {
            "db": self._detect_database(dataset_id),
            "id": dataset_id,
            "retmode": "json",
        }

    @staticmethod
    def _parse_soft_samples(text: str) -> List[Dict[str, Any]]:
        """SOFT ``^SAMPLE``/``!Sample_<key> = <value>`` blocks as sample records.

        A key that repeats (``characteristics_ch1`` normally does) keeps every
        value as a list; a key seen once stays a scalar. Submitter contact
        fields are not copied -- see ``_SKIPPED_SOFT_PREFIXES``.
        """
        samples: List[Dict[str, Any]] = []
        fields: Dict[str, Any] = {}
        for line in text.splitlines():
            if line.startswith("^SAMPLE"):
                fields = {}
                samples.append(
                    {
                        "accession": line.partition("=")[2].strip(),
                        "fields": fields,
                    }
                )
            elif line.startswith("!Sample_") and samples:
                key, sep, value = line[len("!Sample_") :].partition("=")
                if not sep:
                    continue
                key = key.strip()
                value = value.strip()
                if key in fields:
                    existing = fields[key]
                    if isinstance(existing, list):
                        existing.append(value)
                    else:
                        fields[key] = [existing, value]
                else:
                    fields[key] = value
        return samples

    #: Submitter name, e-mail, phone and postal address are in every SOFT
    #: record and are not sample characteristics; they are left out rather than
    #: passed on, and the omission is stated in the metadata.
    _SKIPPED_SOFT_PREFIXES = ("contact_",)

    def _sample_record(self, parsed: Dict[str, Any]) -> Dict[str, Any]:
        record: Dict[str, Any] = {"accession": parsed["accession"]}
        for key, value in parsed["fields"].items():
            if key.startswith(self._SKIPPED_SOFT_PREFIXES):
                continue
            record[key] = value
        return record

    #: One request brings every sample of a series, and a large one takes a
    #: while to build: GSE68086's 285 samples measured 15.4 s on 2026-12-29,
    #: against the 30 s the E-utilities calls use. Bounded, but wide enough
    #: that a big series is answered rather than timed out.
    SOFT_TIMEOUT = 90

    def _fetch_soft(self, accession: str, target: str) -> Dict[str, Any]:
        """SOFT text for ``accession``, or an error naming what went wrong."""
        params = {
            "acc": accession,
            "targ": target,
            "form": "text",
            "view": "brief",
        }
        timeout = max(self.timeout, self.SOFT_TIMEOUT)
        try:
            resp = requests.get(self.ACC_CGI, params=params, timeout=timeout)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": (
                    f"GEO's accession display did not answer within "
                    f"{timeout} seconds for {accession}."
                ),
            }
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to NCBI GEO"}
        url = request_url(resp, self.ACC_CGI)
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": (
                    f"GEO's accession display returned HTTP {resp.status_code} "
                    f"for {accession}; nothing is known about its samples."
                ),
                "url": url,
            }
        # acc.cgi sends no charset, so requests falls back to ISO-8859-1 and
        # every non-ASCII character in a protocol ("3 µg of total RNA") comes
        # back doubly encoded. The records are UTF-8.
        text = (resp.content or b"").decode("utf-8", errors="replace")
        if "^SAMPLE" not in text:
            # A missing accession, a private/embargoed record and a service
            # problem all come back as an HTML page here, so say that the
            # samples were not served rather than that there are none.
            return {
                "status": "error",
                "error": (
                    f"GEO did not serve SOFT sample records for {accession}. "
                    "The accession may be unreleased or withdrawn, or GEO may "
                    "have answered with a web page instead of the record; this "
                    "is not an answer that the record has no samples."
                ),
                "url": url,
            }
        return {"status": "success", "text": text, "url": url}

    @species_params(organism=ENTREZ)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the tool with given arguments."""
        for param in self.required:
            if param not in arguments:
                return {
                    "status": "error",
                    "error": f"Missing required parameter: {param}",
                }

        dataset_id = str(arguments.get("dataset_id", "")).strip()
        if not dataset_id:
            return {"status": "error", "error": "dataset_id is required"}

        limit = arguments.get("limit", 50)
        offset = arguments.get("offset", 0)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 500
        ):
            return {
                "status": "error",
                "error": "limit must be an integer between 1 and 500",
                "parameter": "limit",
            }
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {
                "status": "error",
                "error": "offset must be a non-negative integer",
                "parameter": "offset",
            }

        form = _ACCESSION.fullmatch(dataset_id)
        if not form:
            return {
                "status": "error",
                "error": (
                    f"'{dataset_id}' is not a GEO accession: pass a Series "
                    "(GSE...), a curated DataSet (GDS...) or a Sample (GSM...), "
                    "e.g. GSE12345."
                ),
            }
        accession = f"{form[1].upper()}{form[2]}"
        kind = form[1].lower()

        if kind == "gpl":
            return {
                "status": "error",
                "error": (
                    f"{accession} is a platform, not a series: GEO does not "
                    "serve the samples of a platform (there are up to hundreds "
                    "of thousands). Use geo_search_datasets with platform="
                    f"'{accession}' to find its series, then ask for one of those."
                ),
            }

        # A curated DataSet is a selected subset of its series' samples, so the
        # series' sample list is NOT the DataSet's. Take the accessions the GDS
        # record itself lists and keep only those.
        gds_samples: List[str] = []
        subset_info = None
        series = accession
        if kind == "gds":
            uid_result = self._accession_to_uid(accession, "gds")
            if uid_result.get("status") != "success":
                return uid_result
            self.endpoint = self.endpoint_template
            summary = self._make_request(
                self.endpoint,
                {"db": "gds", "id": uid_result["uid"], "retmode": "json"},
            )
            if summary.get("status") != "success":
                return summary
            record = ((summary.get("data") or {}).get("result") or {}).get(
                uid_result["uid"]
            ) or {}
            gds_samples = [
                str(entry.get("accession"))
                for entry in (record.get("samples") or [])
                if isinstance(entry, dict) and entry.get("accession")
            ]
            subset_info = record.get("subsetinfo") or None
            gse_number = str(record.get("gse") or "").strip()
            if not gse_number:
                return {
                    "status": "error",
                    "error": (
                        f"GEO's record for {accession} does not name the series "
                        "its samples belong to, so they cannot be fetched."
                    ),
                }
            series = f"GSE{gse_number}"

        target = "self" if kind == "gsm" else "gsm"
        fetched = self._fetch_soft(series, target)
        if fetched.get("status") != "success":
            return fetched

        parsed = self._parse_soft_samples(fetched["text"])
        if gds_samples:
            wanted = set(gds_samples)
            parsed = [p for p in parsed if p["accession"] in wanted]

        total = len(parsed)
        page = [self._sample_record(p) for p in parsed[offset : offset + limit]]
        next_offset = offset + len(page)
        has_more = next_offset < total

        metadata: Dict[str, Any] = {
            "source": "NCBI GEO (accession display, SOFT)",
            "query": accession,
            "record_type": form[1].upper(),
            "series": series,
            "total_samples": total,
            "returned": len(page),
            "limit": limit,
            "offset": offset,
            "has_more": has_more,
            "truncated": has_more,
            "next_offset": next_offset if has_more else None,
            "url": fetched["url"],
            "omitted_fields": (
                "Submitter contact fields (!Sample_contact_*) are not returned."
            ),
        }
        if kind == "gds":
            metadata["note"] = (
                f"{accession} is a curated DataSet: these are the "
                f"{len(gds_samples)} samples it selects from {series}, not "
                "every sample of that series."
            )
            if subset_info:
                metadata["subset_info"] = subset_info
        if not page and total == 0:
            metadata["note"] = (
                f"GEO served the SOFT record for {series} but it lists no "
                f"sample matching {accession}."
            )

        return {
            "status": "success",
            "data": {"accession": accession, "samples": page},
            "metadata": metadata,
        }
