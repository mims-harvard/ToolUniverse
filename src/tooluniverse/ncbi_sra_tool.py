"""NCBI SRA (Sequence Read Archive) Tool for NGS/RNA-seq data access."""

import xml.etree.ElementTree as ET
from typing import Any, Dict
import requests
from .ncbi_eutils_tool import NCBIEUtilsTool, esearch_query_disclosure
from .species_forms import ENTREZ, species_params
from .tool_registry import register_tool


@register_tool("NCBISRATool")
class NCBISRATool(NCBIEUtilsTool):
    """NCBI SRA Tool using E-utilities for sequencing run metadata and downloads."""

    _OPERATIONS = {
        "search": "_search_sra_runs",
        "get_run_info": "_get_run_info",
        "get_download_urls": "_get_download_urls",
        "locate_run_files": "_locate_run_files",
        "link_to_biosample": "_link_to_biosample",
    }

    # SRA Data Locator (SDL) v2 — returns verified cloud object locations
    # (S3/GCP), authoritative byte size, md5 checksum, region, and
    # modification date for an SRA run accession.
    _SDL_URL = "https://locate.ncbi.nlm.nih.gov/sdl/2/retrieve"

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.db = "sra"

    @staticmethod
    def _normalize_accessions(arguments: Dict[str, Any]) -> list:
        """Extract and normalize accessions from arguments, always returning a list."""
        accessions = arguments.get("accessions", [])
        if isinstance(accessions, str):
            return [accessions]
        return accessions

    @species_params(organism=ENTREZ)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the SRA tool with given arguments."""
        operation = arguments.get("operation") or self.get_schema_const_operation()
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}

        method_name = self._OPERATIONS.get(operation)
        if not method_name:
            return {"status": "error", "error": f"Unknown operation: {operation}"}

        return getattr(self, method_name)(arguments)

    _SEARCH_FIELDS = {
        "study": "Study",
        "organism": "Organism",
        "strategy": "Strategy",
        "platform": "Platform",
        "source": "Source",
    }

    def _build_search_term(self, arguments: Dict[str, Any]) -> str:
        """Build NCBI SRA search term from arguments."""
        terms = [
            f"{arguments[key]}[{field}]"
            for key, field in self._SEARCH_FIELDS.items()
            if arguments.get(key)
        ]

        # Feature-28B-15 fix: always include free-text query alongside structured filters
        if arguments.get("query"):
            terms.append(arguments["query"])

        if terms:
            return " AND ".join(f"({term})" for term in terms)

        return ""

    def _search_sra_runs(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search SRA database for runs using esearch."""
        try:
            # Build search term
            search_term = self._build_search_term(arguments)

            if not search_term:
                return {
                    "status": "error",
                    "error": "No search criteria provided. Use study, organism, strategy, platform, source, or query.",
                }

            limit = arguments.get("limit", 20)
            offset = arguments.get("offset", 0)
            if (
                isinstance(limit, bool)
                or not isinstance(limit, int)
                or not 1 <= limit <= 100
            ):
                return {
                    "status": "error",
                    "error": "limit must be an integer between 1 and 100",
                    "parameter": "limit",
                }
            if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
                return {
                    "status": "error",
                    "error": "offset must be a non-negative integer",
                    "parameter": "offset",
                }

            # Build esearch parameters
            params = {
                "db": self.db,
                "term": search_term,
                "retmode": "json",
                "retmax": limit,
                "retstart": offset,
                # SRA's esearch has no sort schemas: every name but relevance was
                # answered with "Unknown sort schema ... ignored", so none is sent.
                "usehistory": "y",  # Store results on server for large queries
            }

            # Make request
            result = self._make_request("/esearch.fcgi", params)

            if result["status"] == "error":
                return result

            # Extract UIDs from esearch response
            data = result.get("data", {})
            if isinstance(data, dict):
                esearch_result = data.get("esearchresult", {})
                uids = esearch_result.get("idlist", [])
                count = int(esearch_result.get("count", 0))
                returned = len(uids)
                has_more = offset + returned < count

                payload = {
                    "uids": uids,
                    "count": count,
                    "returned": returned,
                    "offset": offset,
                    "limit": limit,
                    "has_more": has_more,
                    "next_offset": offset + returned if returned and has_more else None,
                    "truncated": has_more,
                    "search_term": search_term,
                }
                # Fix-54A-1: ``search_term`` echoed the term as SUBMITTED, not
                # the one SRA ran. Measured: "RNA-seq zzzqqqxyz
                # nonexistentterm12345" returned count 7209038 -- identical to
                # "RNA-seq" alone -- with both nonsense phrases reported in
                # errorlist.phrasesnotfound and discarded here.
                disclosure = esearch_query_disclosure(esearch_result, source="SRA")
                if disclosure:
                    payload["query_disclosure"] = disclosure
                return {
                    "status": "success",
                    "data": payload,
                    "total_count": count,
                    "url": result.get("url"),
                }
            else:
                return {
                    "status": "error",
                    "error": "Unexpected response format from NCBI",
                }

        except Exception as e:
            return {"status": "error", "error": f"Search failed: {str(e)}"}

    def _get_run_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get metadata for SRA run accessions via efetch XML."""
        try:
            accessions = self._normalize_accessions(arguments)

            if not accessions:
                return {
                    "status": "error",
                    "error": "Missing required parameter: accessions",
                }

            # Build efetch parameters
            params = {
                "db": self.db,
                "id": ",".join(str(acc) for acc in accessions),
                "rettype": "full",
                "retmode": "xml",
            }

            # Make request
            result = self._make_request("/efetch.fcgi", params)

            if result["status"] == "error":
                return result

            # Parse XML response
            data = result.get("data", "")
            if isinstance(data, str):
                try:
                    run_info = self._parse_sra_xml(data)

                    return {
                        "status": "success",
                        "data": run_info,
                        "count": len(run_info),
                        "url": result.get("url"),
                    }
                except Exception as e:
                    return {
                        "status": "error",
                        "error": f"Failed to parse XML response: {str(e)}",
                        "raw_data": data[:1000] if len(data) > 1000 else data,
                    }
            else:
                return {
                    "status": "error",
                    "error": "Unexpected response format from NCBI",
                }

        except Exception as e:
            return {"status": "error", "error": f"Get run info failed: {str(e)}"}

    def _parse_sra_xml(self, xml_data: str) -> list:
        """Parse SRA XML metadata to extract run information."""
        try:
            root = ET.fromstring(xml_data)
            runs = []

            # Find all EXPERIMENT_PACKAGE elements
            for exp_pkg in root.findall(".//EXPERIMENT_PACKAGE"):
                run_info = {}

                # Get RUN information
                run = exp_pkg.find(".//RUN")
                if run is not None:
                    run_info["run_accession"] = run.get("accession", "")
                    run_info["total_spots"] = run.get("total_spots", "")
                    run_info["total_bases"] = run.get("total_bases", "")
                    run_info["published"] = run.get("published", "")

                # Get EXPERIMENT information
                experiment = exp_pkg.find(".//EXPERIMENT")
                if experiment is not None:
                    run_info["experiment_accession"] = experiment.get("accession", "")

                    # Experiment title and free-text design description are the
                    # "experimental design" the tool's description promises;
                    # they were parsed away before.
                    exp_title = experiment.find("TITLE")
                    if exp_title is not None and exp_title.text:
                        run_info["experiment_title"] = exp_title.text
                    design_desc = experiment.find(".//DESIGN_DESCRIPTION")
                    if design_desc is not None and design_desc.text:
                        run_info["design_description"] = design_desc.text

                    # Platform
                    platform = experiment.find(".//PLATFORM")
                    if platform is not None:
                        for child in platform:
                            run_info["platform"] = child.tag
                            instrument = child.find(".//INSTRUMENT_MODEL")
                            if instrument is not None:
                                run_info["instrument"] = instrument.text

                    # Library
                    library = experiment.find(".//LIBRARY_DESCRIPTOR")
                    if library is not None:
                        lib_name = library.find("LIBRARY_NAME")
                        lib_strategy = library.find("LIBRARY_STRATEGY")
                        lib_source = library.find("LIBRARY_SOURCE")
                        lib_selection = library.find("LIBRARY_SELECTION")
                        lib_layout = library.find("LIBRARY_LAYOUT")

                        if lib_name is not None and lib_name.text:
                            run_info["library_name"] = lib_name.text
                        if lib_strategy is not None:
                            run_info["library_strategy"] = lib_strategy.text
                        if lib_source is not None:
                            run_info["library_source"] = lib_source.text
                        if lib_selection is not None:
                            run_info["library_selection"] = lib_selection.text
                        if lib_layout is not None:
                            run_info["library_layout"] = (
                                "PAIRED"
                                if lib_layout.find("PAIRED") is not None
                                else "SINGLE"
                            )

                # Get STUDY information
                study = exp_pkg.find(".//STUDY")
                if study is not None:
                    run_info["study_accession"] = study.get("accession", "")
                    study_title = study.find(".//STUDY_TITLE")
                    if study_title is not None:
                        run_info["study_title"] = study_title.text
                    study_abstract = study.find(".//STUDY_ABSTRACT")
                    if study_abstract is not None and study_abstract.text:
                        run_info["study_abstract"] = study_abstract.text
                    study_type = study.find(".//STUDY_TYPE")
                    if study_type is not None:
                        existing = study_type.get("existing_study_type")
                        if existing:
                            run_info["study_type"] = existing

                # Get SAMPLE information
                sample = exp_pkg.find(".//SAMPLE")
                if sample is not None:
                    run_info["sample_accession"] = sample.get("accession", "")
                    sample_title = sample.find("TITLE")
                    if sample_title is not None and sample_title.text:
                        run_info["sample_title"] = sample_title.text
                    organism = sample.find(".//SCIENTIFIC_NAME")
                    if organism is not None:
                        run_info["organism"] = organism.text
                    # SAMPLE_ATTRIBUTES hold the biological sample metadata
                    # (cell line, tissue, disease, treatment, ...) -- the
                    # "sample information" the tool's description promises and
                    # the reason a caller inspects a run before downloading.
                    # They were dropped entirely; the sibling link_to_biosample
                    # returns only BioSample UIDs, not these values.
                    sample_attributes = []
                    for sa in sample.findall(".//SAMPLE_ATTRIBUTE"):
                        tag = sa.find("TAG")
                        value = sa.find("VALUE")
                        tag_text = tag.text if tag is not None else None
                        value_text = value.text if value is not None else None
                        if tag_text or value_text:
                            sample_attributes.append(
                                {"tag": tag_text, "value": value_text}
                            )
                    if sample_attributes:
                        run_info["sample_attributes"] = sample_attributes

                runs.append(run_info)

            return runs

        except ET.ParseError as e:
            raise Exception(f"XML parsing error: {str(e)}")

    def _get_download_urls(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get FTP, S3, and NCBI download URLs for SRA run accessions."""
        try:
            accessions = self._normalize_accessions(arguments)

            if not accessions:
                return {
                    "status": "error",
                    "error": "Missing required parameter: accessions",
                }

            download_urls = []

            _VALID_PREFIXES = ("SRR", "ERR", "DRR")
            _FTP_BASE = (
                "ftp://ftp-trace.ncbi.nlm.nih.gov/sra/sra-instant/reads/ByRun/sra"
            )

            for accession in accessions:
                if not any(accession.startswith(p) for p in _VALID_PREFIXES):
                    download_urls.append(
                        {
                            "accession": accession,
                            "error": "Invalid accession format. Must start with SRR, ERR, or DRR",
                        }
                    )
                    continue

                prefix = accession[:3]
                acc_num = accession[3:]
                subdir = acc_num[:6] if len(acc_num) >= 6 else acc_num.zfill(6)

                download_urls.append(
                    {
                        "accession": accession,
                        "ftp_url": f"{_FTP_BASE}/{prefix}/{prefix}{subdir}/{accession}/{accession}.sra",
                        "s3_url": f"s3://sra-pub-run-odp/sra/{accession}/{accession}",
                        "ncbi_url": f"https://trace.ncbi.nlm.nih.gov/Traces/sra/?run={accession}",
                        "note": "Use SRA Toolkit (fastq-dump or fasterq-dump) to convert SRA to FASTQ format",
                    }
                )

            return {
                "status": "success",
                "data": download_urls,
                "count": len(download_urls),
            }

        except Exception as e:
            return {"status": "error", "error": f"Get download URLs failed: {str(e)}"}

    def _locate_run_files(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Resolve current cloud download locations + size/md5 via the SDL API.

        The legacy ftp-trace ByRun path is dead (HTTP 404). The SRA Data
        Locator (SDL) v2 service returns the verified object: real https S3/GCP
        link, exact byte size, md5 checksum, region, and modification date.
        """
        try:
            accessions = self._normalize_accessions(arguments)
            if not accessions:
                return {
                    "status": "error",
                    "error": "Missing required parameter: accessions",
                }

            results = []
            _VALID_PREFIXES = ("SRR", "ERR", "DRR")

            for accession in accessions:
                if not any(accession.startswith(p) for p in _VALID_PREFIXES):
                    results.append(
                        {
                            "accession": accession,
                            "error": "Invalid accession format. Must start with SRR, ERR, or DRR",
                        }
                    )
                    continue

                try:
                    resp = requests.get(
                        self._SDL_URL,
                        params={"acc": accession},
                        timeout=self.timeout,
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                except requests.exceptions.RequestException as exc:
                    results.append(
                        {
                            "accession": accession,
                            "error": f"SDL request failed: {str(exc)}",
                        }
                    )
                    continue
                except ValueError as exc:
                    results.append(
                        {
                            "accession": accession,
                            "error": f"SDL returned non-JSON response: {str(exc)}",
                        }
                    )
                    continue

                results.append(self._parse_sdl_result(accession, payload))

            return {
                "status": "success",
                "data": results,
                "count": len(results),
            }

        except Exception as e:
            return {"status": "error", "error": f"Locate run files failed: {str(e)}"}

    @staticmethod
    def _parse_sdl_result(accession: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Parse one SDL v2 response into a structured per-run file record."""
        bundles = payload.get("result", []) or []
        if not bundles:
            return {
                "accession": accession,
                "error": "No result returned by SDL for this accession",
            }

        bundle = bundles[0]
        bundle_status = bundle.get("status")
        if bundle_status not in (200, "200", None):
            return {
                "accession": accession,
                "error": bundle.get("msg", f"SDL status {bundle_status}"),
                "status_code": bundle_status,
            }

        files = []
        for f in bundle.get("files", []) or []:
            locations = [
                {
                    "service": loc.get("service"),
                    "region": loc.get("region"),
                    "link": loc.get("link"),
                }
                for loc in (f.get("locations") or [])
            ]
            files.append(
                {
                    "name": f.get("name"),
                    "type": f.get("type"),
                    "size": f.get("size"),
                    "md5": f.get("md5"),
                    "modification_date": f.get("modificationDate"),
                    "locations": locations,
                }
            )

        return {
            "accession": accession,
            "files": files,
            "file_count": len(files),
        }

    def _link_to_biosample(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Link SRA runs to BioSample records via elink."""
        try:
            accessions = self._normalize_accessions(arguments)

            if not accessions:
                return {
                    "status": "error",
                    "error": "Missing required parameter: accessions",
                }

            # Build elink parameters
            params = {
                "dbfrom": self.db,
                "db": "biosample",
                "id": ",".join(str(acc) for acc in accessions),
                "retmode": "json",
            }

            # Make request
            result = self._make_request("/elink.fcgi", params)

            if result["status"] == "error":
                return result

            # Parse elink response
            data = result.get("data", {})
            if isinstance(data, dict):
                linksets = data.get("linksets", [])
                links = []

                for linkset in linksets:
                    sra_id = linkset.get("ids", [""])[0]
                    linksetdbs = linkset.get("linksetdbs", [])

                    biosample_ids = []
                    for linksetdb in linksetdbs:
                        if linksetdb.get("dbto") == "biosample":
                            biosample_ids.extend(linksetdb.get("links", []))

                    links.append(
                        {
                            "sra_uid": sra_id,
                            "biosample_uids": biosample_ids,
                            "biosample_count": len(biosample_ids),
                        }
                    )

                return {
                    "status": "success",
                    "data": links,
                    "count": len(links),
                    "url": result.get("url"),
                }
            else:
                return {
                    "status": "error",
                    "error": "Unexpected response format from NCBI",
                }

        except Exception as e:
            return {"status": "error", "error": f"Link to BioSample failed: {str(e)}"}
