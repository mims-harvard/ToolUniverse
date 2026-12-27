"""
KEGG Database REST API Tool

This tool provides access to the KEGG (Kyoto Encyclopedia of Genes and Genomes)
database for pathway analysis, gene information, and organism data.
"""

import requests
from typing import Dict, Any, Optional
from .base_tool import BaseTool
from .tool_registry import register_tool


# KEGG's /find stops at this many rows without saying so.
KEGG_FIND_CAP = 10000


def _page(rows, arguments, kind: str, hint: str) -> Dict[str, Any]:
    """One page of parsed rows, with the total and how to get the rest.

    KEGG's /find and /list answer with the whole result set as text and the
    wrapper handed all of it back: `kegg_find_genes` for "insulin" returned
    1.08 MB (every matching gene in every organism) and `kegg_list_organisms`
    1.77 MB, with no page, no total and no way to ask for less.
    """
    try:
        limit = int(arguments.get("limit") or 100)
    except (TypeError, ValueError):
        limit = 100
    try:
        offset = int(arguments.get("offset") or 0)
    except (TypeError, ValueError):
        offset = 0
    limit = max(1, limit)
    offset = max(0, offset)
    total = len(rows)
    page = rows[offset : offset + limit]
    out: Dict[str, Any] = {
        "rows": page,
        "count": len(page),
        "total_found": total,
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(page) < total,
    }
    if out["has_more"]:
        out["truncation_note"] = (
            f"This page holds {len(page)} of {total} {kind}, starting at offset "
            f"{offset}. Raise `limit` or pass `offset`={offset + len(page)} for the "
            f"next page. {hint}"
        )
    elif offset:
        out["truncation_note"] = (
            f"This page holds {len(page)} of {total} {kind}, starting at offset "
            f"{offset}. There are no more after it."
        )
    return out


def _find_page(rows, arguments, kind: str, hint: str) -> Dict[str, Any]:
    """A page of a /find answer, whose total is a floor once KEGG cut it."""
    out = _page(rows, arguments, kind, hint)
    out["total_is_lower_bound"] = len(rows) >= KEGG_FIND_CAP
    if out["total_is_lower_bound"]:
        out["truncation_note"] = (
            f"KEGG itself stops at {KEGG_FIND_CAP} rows, so there are at least "
            f"{len(rows)} {kind} and those past it cannot be reached by paging. "
        ) + out.get("truncation_note", hint)
    return out


class KEGGRESTTool(BaseTool):
    """Base class for KEGG REST API tools."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://rest.kegg.jp"
        self.session = requests.Session()
        self.session.headers.update(
            {"Accept": "text/plain, application/json", "User-Agent": "ToolUniverse/1.0"}
        )
        self.timeout = 30

    def _make_request(
        self, endpoint: str, params: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """Make a request to the KEGG API."""
        url = f"{self.base_url}{endpoint}"
        try:
            response = self.session.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()

            # KEGG API returns text/plain by default, parse as text
            content = response.text.strip()

            # Try to parse as structured data if possible
            if content.startswith("{") or content.startswith("["):
                try:
                    return {"status": "success", "data": response.json()}
                except Exception:
                    pass

            # Return as text data
            return {
                "status": "success",
                "data": content,
                "url": url,
                "content_type": response.headers.get("content-type", "text/plain"),
            }

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"KEGG API request failed: {str(e)}",
                "url": url,
            }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the tool with given arguments."""
        return self._make_request(self.endpoint, arguments)


@register_tool("KEGGSearchPathway")
class KEGGSearchPathway(KEGGRESTTool):
    """Search KEGG pathways by keyword."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint = "/find/pathway"

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search pathways with keyword."""
        keyword = arguments.get("keyword", "")
        if not keyword:
            return {"status": "error", "error": "keyword is required"}

        # KEGG API requires the search term in the URL path
        endpoint = f"{self.endpoint}/{keyword}"
        result = self._make_request(endpoint)

        # Parse pathway results
        if result.get("status") == "success" and isinstance(result.get("data"), str):
            lines = result["data"].split("\n")
            pathways = []
            for line in lines:
                if "\t" in line:
                    parts = line.split("\t", 1)
                    if len(parts) == 2:
                        pathways.append(
                            {"pathway_id": parts[0], "description": parts[1]}
                        )
            paged = _find_page(
                pathways,
                arguments,
                "matching pathways",
                "Narrow the keyword to see fewer.",
            )
            result["data"] = paged.pop("rows")
            result.update(paged)

        return result


@register_tool("KEGGGetPathwayInfo")
class KEGGGetPathwayInfo(KEGGRESTTool):
    """Get detailed pathway information by pathway ID."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint = "/get"

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get pathway information."""
        pathway_id = arguments.get("pathway_id", "")
        if not pathway_id:
            return {"status": "error", "error": "pathway_id is required"}

        # Add pathway prefix if not present
        if not pathway_id.startswith("path:"):
            pathway_id = f"path:{pathway_id}"

        # KEGG API requires the ID in the URL path
        endpoint = f"{self.endpoint}/{pathway_id}"
        result = self._make_request(endpoint)

        # Parse pathway data
        if result.get("status") == "success" and isinstance(result.get("data"), str):
            lines = result["data"].split("\n")
            pathway_info = {
                "pathway_id": pathway_id,
                "raw_data": result["data"],
                "lines": len(lines),
            }
            result["data"] = pathway_info

        return result


@register_tool("KEGGFindGenes")
class KEGGFindGenes(KEGGRESTTool):
    """Find genes by keyword in KEGG database."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint = "/find/genes"

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Find genes with keyword, optionally filtered by organism."""
        keyword = arguments.get("keyword", "")
        if not keyword:
            return {"status": "error", "error": "keyword is required"}

        # Use organism-specific endpoint when provided (e.g., /find/hsa/ALDH)
        organism = arguments.get("organism", "").strip()
        if organism:
            endpoint = f"/find/{organism}/{keyword}"
        else:
            endpoint = f"{self.endpoint}/{keyword}"
        result = self._make_request(endpoint)

        # Parse gene results
        if result.get("status") == "success" and isinstance(result.get("data"), str):
            lines = result["data"].split("\n")
            genes = []
            for line in lines:
                if "\t" in line:
                    parts = line.split("\t", 1)
                    if len(parts) == 2:
                        genes.append({"gene_id": parts[0], "description": parts[1]})
            paged = _find_page(
                genes,
                arguments,
                "matching genes",
                "Pass `organism` (e.g. 'hsa') to search one species instead of all "
                "of KEGG.",
            )
            result["data"] = paged.pop("rows")
            result.update(paged)

        return result


@register_tool("KEGGGetGeneInfo")
class KEGGGetGeneInfo(KEGGRESTTool):
    """Get detailed gene information by gene ID."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint = "/get"

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get gene information."""
        gene_id = arguments.get("gene_id", "")
        if not gene_id:
            return {"status": "error", "error": "gene_id is required"}

        # KEGG API requires the ID in the URL path
        endpoint = f"{self.endpoint}/{gene_id}"
        result = self._make_request(endpoint)

        # Parse gene data
        if result.get("status") == "success" and isinstance(result.get("data"), str):
            lines = result["data"].split("\n")
            gene_info = {
                "gene_id": gene_id,
                "raw_data": result["data"],
                "lines": len(lines),
            }
            result["data"] = gene_info

        return result


@register_tool("KEGGListOrganisms")
class KEGGListOrganisms(KEGGRESTTool):
    """List available organisms in KEGG database."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        # KEGG retired /list/organism (confirmed live: HTTP 400) -- /list/genome
        # returns the same organism catalog under a "T-number\tcode; description"
        # format instead of the old 3-column layout.
        self.endpoint = "/list/genome"

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List organisms."""
        arguments = arguments or {}
        result = self._make_request(self.endpoint)

        # Parse organism list: each line is "T01001\thsa; Homo sapiens (human)".
        if result.get("status") == "success" and isinstance(result.get("data"), str):
            lines = result["data"].split("\n")
            organisms = []
            for line in lines:
                if "\t" not in line:
                    continue
                genome_id, rest = line.split("\t", 1)
                organism_code, _, description = rest.partition("; ")
                organisms.append(
                    {
                        "organism_code": organism_code,
                        "organism_name": description or organism_code,
                        "description": description,
                        "kegg_genome_id": genome_id,
                    }
                )
            keyword = str(arguments.get("keyword") or "").strip().lower()
            if keyword:
                organisms = [
                    row
                    for row in organisms
                    if keyword == row["organism_code"].lower()
                    or keyword in row["organism_name"].lower()
                ]
            paged = _page(
                organisms,
                arguments,
                "KEGG genomes",
                "Pass `keyword` (e.g. 'zebrafish' or 'Danio') to look one up.",
            )
            result["data"] = paged.pop("rows")
            result.update(paged)

        return result
