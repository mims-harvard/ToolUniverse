"""
ArrayExpress Database Tool (Original Source)

This tool provides access to the ORIGINAL ArrayExpress database for functional
genomics experiments including microarray and RNA-seq data.

ArrayExpress is the authoritative source for functional genomics data. While the
underlying infrastructure has migrated to BioStudies, this tool specifically
accesses the ArrayExpress collection, maintaining the original ArrayExpress
interface and data structure.
"""

import requests
from typing import Any, Dict, Optional
from .base_tool import BaseTool
from .species_forms import SCIENTIFIC, find_species, species_params
from .tool_registry import register_tool


# The dog is filed under both names.
_ALSO_FILED_AS = {"Canis lupus familiaris": "Canis familiaris"}


def _all_words(text: Any) -> str:
    """BioStudies joins plain words with OR; this asks for all of them."""
    words = str(text).replace('"', " ").replace("\\", " ").split()
    return "({})".format(" AND ".join(f'"{word}"' for word in words))


def _filed_under(species: Any) -> str:
    """The query for experiments whose organism is ``species``."""
    name = " ".join(str(species).replace('"', " ").replace("\\", " ").split())
    names = [name, _ALSO_FILED_AS.get(name)]
    return "({})".format(" OR ".join(f'organism:"{n}"' for n in names if n))


@register_tool("ArrayExpressRESTTool")
class ArrayExpressRESTTool(BaseTool):
    """
    ArrayExpress REST API tool - Original ArrayExpress Database.

    Accesses the official ArrayExpress functional genomics database.
    ArrayExpress is the authoritative source for gene expression data,
    microarray experiments, and RNA-seq studies from EBI.

    The database infrastructure uses BioStudies backend for improved
    performance and integration, but this tool specifically queries
    the ArrayExpress collection to maintain the original data source.
    """

    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        # ArrayExpress collection via BioStudies API
        # This IS the original ArrayExpress - just modern infrastructure
        self.base_url = "https://www.ebi.ac.uk/biostudies/api/v1"
        self.collection = "arrayexpress"  # Original ArrayExpress data
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "User-Agent": "ToolUniverse/ArrayExpress/1.0",
            }
        )
        self.timeout = 30

    def _build_url(self, args: Dict[str, Any]) -> str:
        """Build URL from endpoint template and arguments (BioStudies API)"""
        tool_name = self.tool_config.get("name", "")

        if tool_name == "arrayexpress_search_experiments":
            return f"{self.base_url}/search"

        elif tool_name == "arrayexpress_get_experiment":
            experiment_id = args.get("experiment_id", "")
            if experiment_id:
                return f"{self.base_url}/studies/{experiment_id}"

        elif tool_name == "arrayexpress_get_experiment_files":
            experiment_id = args.get("experiment_id", "")
            if experiment_id:
                return f"{self.base_url}/studies/{experiment_id}"

        elif tool_name == "arrayexpress_get_experiment_samples":
            experiment_id = args.get("experiment_id", "")
            if experiment_id:
                return f"{self.base_url}/studies/{experiment_id}"

        return f"{self.base_url}/search"

    @staticmethod
    def _search_query(args: Dict[str, Any], species_query) -> str:
        """Keywords, species and array platform, all of which must match."""
        parts = []
        if args.get("keywords"):
            parts.append(args["keywords"])
        if args.get("species"):
            parts.append(species_query(args["species"]))
        if args.get("array"):
            parts.append(_all_words(args["array"]))
        return parts[0] if len(parts) == 1 else " AND ".join(f"({p})" for p in parts)

    def _build_params(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Build query parameters for BioStudies API"""
        params = {}
        tool_name = self.tool_config.get("name", "")

        if tool_name == "arrayexpress_search_experiments":
            query = self._search_query(args, _filed_under)
            if query:  # '*' finds nothing, no query finds everything
                params["query"] = query

            # CRITICAL: Always filter to ArrayExpress collection
            # This ensures we query the ORIGINAL ArrayExpress database only,
            # not the broader BioStudies repository
            params["collection"] = "arrayexpress"

            # Fetch a stable 100-row upstream window, then slice the exact
            # caller offset in run(). Mapping offset directly with
            # ``offset // limit`` silently rounded arbitrary offsets down
            # (offset=5, limit=10 returned offset=0 verbatim).
            params["pageSize"] = 100

            # BioStudies uses 1-based page numbers (page=0 is normalized to 1).
            offset = args.get("offset", 0)
            page_size = params["pageSize"]
            params["page"] = (offset // page_size) + 1

        return params

    @species_params(species=SCIENTIFIC)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the BioStudies API call for ArrayExpress data"""
        try:
            tool_name = self.tool_config.get("name", "")
            if tool_name == "arrayexpress_search_experiments":
                limit = arguments.get("limit", 10)
                offset = arguments.get("offset", 0)
                if (
                    isinstance(limit, bool)
                    or not isinstance(limit, int)
                    or not 1 <= limit <= 100
                ):
                    return {
                        "status": "error",
                        "error": "limit must be an integer between 1 and 100",
                    }
                if (
                    isinstance(offset, bool)
                    or not isinstance(offset, int)
                    or offset < 0
                ):
                    return {
                        "status": "error",
                        "error": "offset must be a non-negative integer",
                    }

            url = self._build_url(arguments)
            params = self._build_params(arguments)

            response = self.session.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()

            # Check content type
            content_type = response.headers.get("content-type", "")
            if "json" not in content_type.lower():
                return {
                    "status": "error",
                    "error": f"API returned non-JSON content: {content_type}",
                    "url": response.url,
                }

            data = response.json()

            # A name such as 'axolotl' is no organism there, but may be a word.
            species = arguments.get("species")
            as_word = False
            if (
                tool_name == "arrayexpress_search_experiments"
                and species
                and not data.get("totalHits")
                and find_species(species) is None
            ):
                word_params = dict(
                    params, query=self._search_query(arguments, _all_words)
                )
                response = self.session.get(
                    url, params=word_params, timeout=self.timeout
                )
                response.raise_for_status()
                data = response.json()
                if data.get("totalHits"):
                    params, as_word = word_params, True

            # Transform BioStudies response to match expected ArrayExpress format
            if tool_name == "arrayexpress_search_experiments":
                # BioStudies search response
                hits = data.get("hits", [])
                upstream_page_size = params["pageSize"]
                within_page = offset % upstream_page_size
                required = within_page + limit
                combined_hits = list(hits)
                total_hits = int(data.get("totalHits", len(combined_hits)))
                total_hits_exact = bool(data.get("isTotalHitsExact", False))
                last_page_hits = hits
                upstream_start = (params["page"] - 1) * upstream_page_size
                if (
                    required > len(combined_hits)
                    and upstream_start + len(combined_hits) < total_hits
                ):
                    next_params = dict(params, page=params["page"] + 1)
                    next_response = self.session.get(
                        url, params=next_params, timeout=self.timeout
                    )
                    next_response.raise_for_status()
                    next_content_type = next_response.headers.get("content-type", "")
                    if "json" not in next_content_type.lower():
                        return {
                            "status": "error",
                            "error": f"API returned non-JSON content: {next_content_type}",
                            "url": next_response.url,
                        }
                    next_data = next_response.json()
                    last_page_hits = next_data.get("hits", [])
                    combined_hits.extend(last_page_hits)
                    total_hits = max(
                        total_hits,
                        int(next_data.get("totalHits", total_hits)),
                    )
                    total_hits_exact = total_hits_exact or bool(
                        next_data.get("isTotalHitsExact", False)
                    )
                selected_hits = combined_hits[within_page : within_page + limit]
                covered_through = upstream_start + len(combined_hits)
                total_hits = max(total_hits, covered_through)
                buffered_more = within_page + len(selected_hits) < len(combined_hits)
                has_more = (
                    offset + len(selected_hits) < total_hits
                    if total_hits_exact
                    else (
                        buffered_more
                        or len(last_page_hits) == upstream_page_size
                        or offset + len(selected_hits) < total_hits
                    )
                )
                transformed_data = {
                    "experiments": selected_hits,
                    "totalHits": total_hits,
                    "totalHitsExact": total_hits_exact,
                    "totalHitsRelation": "exact" if total_hits_exact else "lower_bound",
                    "returned": len(selected_hits),
                    "offset": offset,
                    "limit": limit,
                    "has_more": has_more,
                    "next_offset": offset + len(selected_hits) if has_more else None,
                    "result_set_complete": offset == 0 and not has_more,
                    "page": data.get("page", params["page"]),
                    "pageSize": limit,
                }
                if not total_hits_exact:
                    transformed_data["totalHitsWarning"] = (
                        "BioStudies reports isTotalHitsExact=false; totalHits is a "
                        "lower bound that can increase on later pages. Continue "
                        "with next_offset while has_more is true."
                    )
                found = {
                    "status": "success",
                    "data": transformed_data,
                    "count": len(selected_hits),
                    "url": response.url,
                }
                if as_word:
                    found["species_note"] = (
                        f"No experiment is filed under the organism {species!r}. "
                        "These only mention the word and may be of other species; "
                        "a scientific name ('Mus musculus') filters by organism."
                    )
                return found

            elif tool_name == "arrayexpress_get_experiment":
                # BioStudies study response
                return {
                    "status": "success",
                    "data": data,
                    "url": response.url,
                }

            elif tool_name == "arrayexpress_get_experiment_files":
                # Extract files from BioStudies study
                files = []
                if "section" in data:
                    section = data.get("section", {})
                    files = self._extract_files_from_section(section)

                return {
                    "status": "success",
                    "data": files,
                    "count": len(files),
                    "url": response.url,
                }

            elif tool_name == "arrayexpress_get_experiment_samples":
                # Extract samples from BioStudies study
                samples = []
                if "section" in data:
                    section = data.get("section", {})
                    samples = self._extract_samples_from_section(section)

                return {
                    "status": "success",
                    "data": samples,
                    "count": len(samples),
                    "url": response.url,
                }

            else:
                # Generic response
                return {
                    "status": "success",
                    "data": data,
                    "url": response.url,
                }

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"BioStudies API error: {str(e)}",
                "url": url if "url" in locals() else None,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error: {str(e)}",
                "url": url if "url" in locals() else None,
            }

    @classmethod
    def _iter_file_dicts(cls, entries):
        """Yield file dicts from a BioStudies "files" value of any nesting depth."""
        for entry in entries:
            if isinstance(entry, dict):
                yield entry
            elif isinstance(entry, list):
                yield from cls._iter_file_dicts(entry)

    def _extract_files_from_section(self, section: Dict[str, Any]) -> list:
        """Extract files from a BioStudies section"""
        files = []

        # Add files from current section. BioStudies nests the file entries one
        # level deeper as a list of lists ("files": [[{...}, {...}]]), so a plain
        # isinstance(entry, dict) check silently skipped every file and the tool
        # reported 0 files for experiments that have them.
        if "files" in section and isinstance(section["files"], list):
            for file_obj in self._iter_file_dicts(section["files"]):
                # BioStudies records each file's role (raw data, processed
                # data, IDF/SDRF MAGE-TAB annotation) only in its ``attributes``
                # list; the top-level ``type`` is the bare literal "file" for
                # every one of them. Dropping ``attributes`` left callers unable
                # to tell a processed-data matrix from a MAGE-TAB annotation
                # file -- a distinction this tool's description promises -- so
                # the name/value pairs are passed through.
                attributes = file_obj.get("attributes")
                files.append(
                    {
                        "name": file_obj.get("path", file_obj.get("name", "")),
                        "size": file_obj.get("size", 0),
                        "type": file_obj.get("type", ""),
                        "attributes": attributes
                        if isinstance(attributes, list)
                        else [],
                    }
                )

        # Recursively extract from subsections
        # Note: BioStudies subsections can be a list of lists
        if "subsections" in section and isinstance(section["subsections"], list):
            for subsection_group in section["subsections"]:
                # Handle both list of dicts and list of lists
                if isinstance(subsection_group, list):
                    for subsection in subsection_group:
                        if isinstance(subsection, dict):
                            files.extend(self._extract_files_from_section(subsection))
                elif isinstance(subsection_group, dict):
                    files.extend(self._extract_files_from_section(subsection_group))

        return files

    def _extract_samples_from_section(self, section: Dict[str, Any]) -> list:
        """Extract sample information from a BioStudies section"""
        samples = []

        # Fix-R14C-2: the literal "Samples" section is just a wrapper
        # carrying aggregate summary attributes (e.g. "Sample count", plus
        # one "Experimental Factors" attribute per factor -- which the dict
        # build below collapses to just the last one on name collision) --
        # not per-sample data. Confirmed live via the raw BioStudies API
        # (E-GEOD-33447) that the actual per-sample-group records live one
        # level deeper, under a "Source Characteristics" subsection, as
        # "Characteristics Table" entries (one per distinct combination of
        # characteristics, e.g. age/tissue). Match those instead of the
        # aggregate wrapper; "sample" (singular) is kept for any submission
        # that uses that type directly on an individual record.
        section_type = section.get("type", "")
        if section_type.lower() in ["sample", "characteristics table"]:
            # Extract sample attributes
            if "attributes" in section and isinstance(section["attributes"], list):
                sample_data = {}
                for attr in section["attributes"]:
                    if isinstance(attr, dict):
                        sample_data[attr.get("name", "")] = attr.get("value", "")
                if sample_data:
                    samples.append(sample_data)

        # Look for subsections that might contain sample data
        # Note: BioStudies subsections can be a list of lists
        if "subsections" in section and isinstance(section["subsections"], list):
            for subsection_group in section["subsections"]:
                # Handle both list of dicts and list of lists
                if isinstance(subsection_group, list):
                    for subsection in subsection_group:
                        if isinstance(subsection, dict):
                            samples.extend(
                                self._extract_samples_from_section(subsection)
                            )
                elif isinstance(subsection_group, dict):
                    samples.extend(self._extract_samples_from_section(subsection_group))

        return samples
