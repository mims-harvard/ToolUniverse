"""
BioStudies Database Tool

BioStudies is a comprehensive repository for biological study data at EMBL-EBI.
It hosts data from various collections including ArrayExpress, and supports
diverse data types from genomics to imaging and clinical trials.

This tool provides access to the BioStudies API for searching and retrieving
biological study information.
"""

import requests
from typing import Any, Dict
from .base_tool import BaseTool
from .lazy_markitdown import MARKITDOWN_AVAILABLE, MarkItDown
from .tool_registry import register_tool


@register_tool("BioStudiesRESTTool")
class BioStudiesRESTTool(BaseTool):
    """
    BioStudies REST API tool.

    BioStudies is a general-purpose repository for biological studies at EMBL-EBI.
    It provides access to diverse study types including genomics, transcriptomics,
    proteomics, imaging, and more.
    """

    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        self.base_url = "https://www.ebi.ac.uk/biostudies/api/v1"
        self.session = requests.Session()
        self.session.headers.update(
            {"Accept": "application/json", "User-Agent": "ToolUniverse/1.0"}
        )
        self.timeout = 30

        # Initialize MarkItDown if available
        if MARKITDOWN_AVAILABLE:
            self.md_converter = MarkItDown()
        else:
            self.md_converter = None

    def _build_url(self, args: Dict[str, Any]) -> str:
        """Build URL from arguments"""
        tool_name = self.tool_config.get("name", "")

        if tool_name == "biostudies_search":
            return f"{self.base_url}/search"

        elif tool_name == "biostudies_get_study":
            accession = args.get("accession", "")
            if accession:
                return f"{self.base_url}/studies/{accession}"

        elif tool_name == "biostudies_get_study_files":
            accession = args.get("accession", "")
            if accession:
                # The study record is NOT the file manifest. A study whose files
                # are described by a file list (every BioImage Archive S-BIAD
                # study, among others) carries no file entries in its sections
                # at all, so reading them returned an empty list as a fact:
                # measured 2026-12-28, S-BIAD144 has 223 files and answered 0,
                # S-BIAD570 118 and answered 0, S-BIAD1024 52 and answered 0.
                # /files/{accession} is the manifest endpoint, with its own
                # recordsTotal, and it covers the section-file studies too.
                return f"{self.base_url}/files/{accession}"

        elif tool_name == "biostudies_search_by_collection":
            # Collection goes in URL path per API docs: /api/v1/{collection}/search
            collection = args.get("collection", "")
            if collection:
                return f"{self.base_url}/{collection}/search"
            return f"{self.base_url}/search"

        return f"{self.base_url}/search"

    def _build_params(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Build query parameters for BioStudies API"""
        params = {}
        tool_name = self.tool_config.get("name", "")

        if tool_name in ["biostudies_search", "biostudies_search_by_collection"]:
            # Build search query
            if "query" in args:
                params["query"] = args["query"]
            else:
                params["query"] = "*"  # Default to all

            # Note: for biostudies_search_by_collection, collection is in URL path, not params
            # For biostudies_search, collection can still be used as a filter
            if tool_name == "biostudies_search" and "collection" in args:
                params["collection"] = args["collection"]

            # Pagination
            page_size = args.get("pageSize", args.get("limit", 10))
            params["pageSize"] = min(page_size, 100)

            page = args.get("page", 1)
            params["page"] = page

            # Sorting
            if "sortBy" in args:
                params["sortBy"] = args["sortBy"]
            if "sortOrder" in args:
                params["sortOrder"] = args["sortOrder"]

        elif tool_name == "biostudies_get_study_files":
            # /files/{accession} pages with DataTables-style start/length.
            params["start"] = self._file_offset(args)
            params["length"] = self._file_limit(args)

        return params

    @staticmethod
    def _file_limit(args: Dict[str, Any]) -> int:
        value = args.get("limit")
        if value is None:
            return 100
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("limit must be an integer between 1 and 500")
        if not 1 <= value <= 500:
            raise ValueError("limit must be an integer between 1 and 500")
        return value

    @staticmethod
    def _file_offset(args: Dict[str, Any]) -> int:
        value = args.get("offset")
        if value is None:
            return 0
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("offset must be a non-negative integer")
        return value

    @staticmethod
    def _file_record(row: Dict[str, Any]) -> Dict[str, Any]:
        """One /files row as a {path, size, type, attributes} record.

        Everything beyond the structural columns is a per-file annotation the
        depositor attached (staining, treatment, channels, figure number...),
        which the study-section reading used to surface as ``attributes``.
        """
        structural = {"Name", "Size", "Section", "path", "type", "size"}
        attributes = [
            {"name": key, "value": str(value)}
            for key, value in row.items()
            if key not in structural and value not in (None, "")
        ]
        return {
            "path": row.get("path") or row.get("Name") or "",
            "name": row.get("Name"),
            "size": row.get("size") if row.get("size") is not None else row.get("Size"),
            "type": row.get("type") or row.get("file_type") or "",
            "section": row.get("Section"),
            "attributes": attributes,
        }

    def _study_file_count(self, accession: str):
        """What /studies/{accession}/info says, so "no files" can be checked.

        BioStudies answers /files/<unknown accession> with HTTP 200 and
        ``recordsTotal: 0``, which is the same body as a real study with no
        files. /studies/<unknown>/info answers ``{}``, so the two can be told
        apart. Returns (study_exists, declared_file_count), or (None, None) when
        the probe itself fails.
        """
        try:
            response = self.session.get(
                f"{self.base_url}/studies/{accession}/info", timeout=self.timeout
            )
            if response.status_code == 404:
                return False, None
            response.raise_for_status()
            info = response.json()
        except Exception:
            return None, None
        if not isinstance(info, dict) or not info:
            return False, None
        count = info.get("files")
        return True, count if isinstance(count, int) else None

    def _files_from_manifest(
        self, data: Any, params: Dict[str, Any], url: str, accession: str = ""
    ) -> Dict[str, Any]:
        """Shape the /files/{accession} answer, disclosing the page it is."""
        rows = data.get("data") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            rows = []
        files = [self._file_record(row) for row in rows if isinstance(row, dict)]

        total = data.get("recordsTotal") if isinstance(data, dict) else None
        filtered = data.get("recordsFiltered") if isinstance(data, dict) else None
        paging_total = filtered if isinstance(filtered, int) else total
        start = params.get("start", 0)
        has_more = bool(
            isinstance(paging_total, int) and start + len(files) < paging_total
        )
        metadata = {
            "source": "EBI BioStudies file manifest (/files/{accession})",
            "records_total": total,
            "records_filtered": filtered,
            "returned": len(files),
            "offset": start,
            "limit": params.get("length"),
            "has_more": has_more,
            "truncated": has_more or start > 0,
            "next_offset": start + len(files) if has_more and files else None,
        }

        if not files and start == 0 and accession:
            exists, declared = self._study_file_count(accession)
            if exists is False:
                return {
                    "status": "error",
                    "error": (
                        f"No BioStudies study with accession '{accession}'. An "
                        "accession it does not hold is answered with an empty file "
                        "manifest, not an error, so this was checked against "
                        "/studies/{accession}/info."
                    ),
                    "url": url,
                }
            metadata["study_exists"] = exists
            metadata["declared_file_count"] = declared
            if isinstance(declared, int) and declared > 0:
                metadata["warning"] = (
                    f"BioStudies reports {declared} files for {accession} but its "
                    "file manifest returned none; the manifest may be rebuilding."
                )

        return {
            "status": "success",
            "data": files,
            "count": len(files),
            "url": url,
            "metadata": metadata,
        }

    def _convert_html_to_markdown(self, html_content: str, url: str) -> str:
        """Convert HTML content to Markdown using markitdown"""
        if not self.md_converter:
            return html_content

        try:
            # markitdown expects file-like or string
            result = self.md_converter.convert_stream(html_content)
            return (
                result.text_content if hasattr(result, "text_content") else str(result)
            )
        except Exception as e:
            return f"[Could not convert HTML to Markdown: {str(e)}]\n\n{html_content[:500]}..."

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the BioStudies API call"""
        try:
            tool_name = self.tool_config.get("name", "")
            if tool_name in ["biostudies_search", "biostudies_search_by_collection"]:
                page_size = arguments.get("pageSize", arguments.get("limit", 10))
                page = arguments.get("page", 1)
                if (
                    isinstance(page_size, bool)
                    or not isinstance(page_size, int)
                    or not 1 <= page_size <= 100
                ):
                    return {
                        "status": "error",
                        "error": "pageSize must be an integer between 1 and 100",
                    }
                if isinstance(page, bool) or not isinstance(page, int) or page < 1:
                    return {
                        "status": "error",
                        "error": "page must be a positive 1-based integer",
                    }
            if tool_name == "biostudies_get_study_files":
                if not arguments.get("accession"):
                    return {
                        "status": "error",
                        "error": "accession is required, e.g. 'S-BIAD144'",
                    }
                try:
                    self._file_limit(arguments)
                    self._file_offset(arguments)
                except ValueError as exc:
                    return {"status": "error", "error": str(exc)}
            url = self._build_url(arguments)
            params = self._build_params(arguments)

            response = self.session.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()

            # Check content type
            content_type = response.headers.get("content-type", "")

            if "json" in content_type.lower():
                data = response.json()

                # Format response based on tool type
                if tool_name in [
                    "biostudies_search",
                    "biostudies_search_by_collection",
                ]:
                    hits = data.get("hits", [])
                    page = int(data.get("page", params.get("page", 1)))
                    page_size = int(
                        data.get("pageSize", params.get("pageSize", len(hits)))
                    )
                    covered_through = (page - 1) * page_size + len(hits)
                    total_hits = max(int(data.get("totalHits", 0)), covered_through)
                    total_hits_exact = bool(data.get("isTotalHitsExact", False))
                    has_more = (
                        covered_through < total_hits
                        if total_hits_exact
                        else len(hits) == page_size or covered_through < total_hits
                    )
                    formatted = {
                        "hits": hits,
                        "totalHits": total_hits,
                        "totalHitsExact": total_hits_exact,
                        "totalHitsRelation": (
                            "exact" if total_hits_exact else "lower_bound"
                        ),
                        "page": page,
                        "pageSize": page_size,
                        "returned": len(hits),
                        "has_more": has_more,
                        "next_page": page + 1 if has_more else None,
                        "result_set_complete": page == 1 and not has_more,
                        "sortBy": data.get("sortBy"),
                        "sortOrder": data.get("sortOrder"),
                    }
                    if not total_hits_exact:
                        formatted["totalHitsWarning"] = (
                            "BioStudies reports isTotalHitsExact=false; totalHits "
                            "is a lower bound that can increase on later pages."
                        )
                    return {
                        "status": "success",
                        "data": formatted,
                        "count": len(hits),
                        "url": response.url,
                    }

                elif tool_name == "biostudies_get_study":
                    return {
                        "status": "success",
                        "data": data,
                        "url": response.url,
                    }

                elif tool_name == "biostudies_get_study_files":
                    return self._files_from_manifest(
                        data,
                        params,
                        response.url,
                        accession=str(arguments.get("accession", "")),
                    )

                else:
                    # Generic response
                    return {
                        "status": "success",
                        "data": data,
                        "url": response.url,
                    }

            elif "html" in content_type.lower():
                # Handle HTML response using markitdown
                html_content = response.text

                if self.md_converter:
                    markdown_content = self._convert_html_to_markdown(
                        html_content, response.url
                    )
                    return {
                        "status": "success",
                        "data": {
                            "format": "markdown",
                            "content": markdown_content,
                            "original_format": "html",
                            "note": "HTML response converted to Markdown using markitdown",
                        },
                        "url": response.url,
                    }
                else:
                    return {
                        "status": "warning",
                        "data": {
                            "format": "html",
                            "content": html_content,
                            "note": "HTML response returned (markitdown not available for conversion)",
                        },
                        "url": response.url,
                    }

            else:
                # Unknown content type
                return {
                    "status": "warning",
                    "data": {
                        "format": content_type,
                        "content": response.text,
                        "note": f"Unexpected content type: {content_type}",
                    },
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
