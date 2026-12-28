# scicrunch_rrid_tool.py
"""
SciCrunch RRID resolver tool for ToolUniverse.

RRIDs (Research Resource Identifiers) are the citation standard journals
increasingly require for antibodies, cell lines, model organisms,
plasmids, and software/tools, so a paper's methods section can be resolved
to exactly which resource was used. ToolUniverse already has a dedicated,
richer Antibody Registry tool for the AB_ prefix (the majority of RRIDs);
this tool resolves any RRID prefix through SciCrunch's own registry,
covering the categories that tool does not: SCR_ (software/tools),
cell lines, organisms, and plasmids, plus serving as a general fallback.

API: https://scicrunch.org/resolver
No authentication required.
"""

from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

RESOLVER_URL = "https://scicrunch.org/resolver"


def _names(entries: Any) -> List[str]:
    """Flatten SciCrunch's list-of-{name:...} fields to plain strings."""
    if not isinstance(entries, list):
        return []
    return [e.get("name") for e in entries if isinstance(e, dict) and e.get("name")]


def _alternate_identifiers(entries: Any) -> List[str]:
    """Flatten SciCrunch's alternateIdentifiers to plain identifier strings.

    Each entry carries a ``curie`` (e.g. "CLO:CLO_0003684", "bdsc:25709"),
    an ``identifier`` (e.g. "SCR_024705", "BL25709"), or both; the curie is the
    canonical cross-reference, the identifier a secondary/host id. Both are
    kept, deduplicated, in order.
    """
    if not isinstance(entries, list):
        return []
    out: List[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for key in ("curie", "identifier"):
            value = entry.get(key)
            if value and value not in out:
                out.append(value)
    return out


def _vendors(entries: Any) -> List[Dict[str, Any]]:
    """SciCrunch's vendor/catalogue entries for one resolver record.

    A cell line is sold by many repositories, and the resolver carries one
    record per vendor/catalogue number, each with its own proper citation.
    An entry with neither a name nor a catalogue number is an empty
    placeholder (the record whose citation is the bare RRID) and is skipped.
    """
    out: List[Dict[str, Any]] = []
    if not isinstance(entries, list):
        return out
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name") or None
        catalog_number = entry.get("catalogNumber") or None
        if not name and not catalog_number:
            continue
        vendor = {
            "name": name,
            "catalog_number": catalog_number,
            "uri": entry.get("uri") or None,
        }
        if vendor not in out:
            out.append(vendor)
    return out


def _issues(block: Any) -> List[Dict[str, Any]]:
    """Flatten a resolver record's curation issues.

    ``issues`` holds "direct" problems with this vendor/catalogue entry and
    "indirect" ones inherited from another entry for the same resource. A
    "Discontinued" flag lives here and nowhere else, so a caller that never
    sees it can cite a catalogue number that can no longer be bought.
    """
    out: List[Dict[str, Any]] = []
    if not isinstance(block, dict):
        return out
    for kind in ("direct", "indirect"):
        for entry in block.get(kind) or []:
            if not isinstance(entry, dict):
                continue
            issue = {
                "issue": entry.get("issue"),
                "vendor": entry.get("vendor"),
                "catalog_number": entry.get("catalogNumber"),
                "comments": entry.get("comments"),
                "discontinued": bool(entry.get("discontinued")),
                "direct": kind == "direct",
            }
            if issue not in out:
                out.append(issue)
    return out


def _availability(entries: Any) -> List[str]:
    """SciCrunch availability/licence keywords, e.g. "Restricted", "Available"."""
    if not isinstance(entries, list):
        return []
    out: List[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        value = entry.get("keyword") or entry.get("description")
        if value and value not in out:
            out.append(value)
    return out


@register_tool("SciCrunchRRIDTool")
class SciCrunchRRIDTool(BaseTool):
    """
    Tool for resolving Research Resource Identifiers (RRIDs) via SciCrunch.

    Supports any RRID prefix (antibodies, software/tools, cell lines,
    organisms, plasmids), returning the resource's name, description,
    category, and citation.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "resolve_rrid"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the RRID resolution."""
        try:
            if self.operation == "resolve_rrid":
                return self._resolve_rrid(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"SciCrunch request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to SciCrunch. Check network.",
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {"status": "error", "error": f"SciCrunch returned HTTP {code}"}
        except ValueError:
            return {
                "status": "error",
                "error": "SciCrunch returned a non-JSON response",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error querying SciCrunch: {str(e)}",
            }

    def _resolve_rrid(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Resolve one RRID to its resource record."""
        rrid = (arguments.get("rrid") or "").strip()
        if not rrid:
            return {
                "status": "error",
                "error": "rrid is required, e.g. 'RRID:SCR_002526' or "
                "'SCR_002526'. Prefix is optional.",
            }

        identifier = rrid if rrid.upper().startswith("RRID:") else f"RRID:{rrid}"
        response = requests.get(
            f"{RESOLVER_URL}/{identifier}.json", timeout=self.timeout
        )
        if response.status_code == 404:
            return {
                "status": "error",
                "error": f"No SciCrunch record for '{rrid}'.",
            }
        response.raise_for_status()
        payload = response.json()
        hits = (payload.get("hits") or {}).get("hits") or []
        if not hits:
            return {
                "status": "error",
                "error": f"No SciCrunch record for '{rrid}'.",
            }

        total = (payload.get("hits") or {}).get("total")
        if isinstance(total, dict):
            total = total.get("value")
        if not isinstance(total, int) or isinstance(total, bool):
            total = len(hits)

        # One RRID resolves to one record per vendor/catalogue number: HeLa
        # (RRID:CVCL_0030) has 30, and they are not duplicates -- each carries
        # its own properCitation ("BCRJ Cat# 0100, ..." vs "ATCC Cat#
        # CRL-7923, ..."), its own vendor entry and its own curation issues.
        # Only the first was read, so the caller saw one arbitrary vendor's
        # citation presented as the citation and never learned that the others,
        # or a "Discontinued" flag, existed. The scalar fields (name,
        # description, categories, cross-references) are identical across the
        # records, so the single-record shape is kept and the per-vendor detail
        # is collected across all of them.
        source = hits[0].get("_source") or {}
        item = source.get("item") or {}
        rrid_info = source.get("rrid") or {}

        proper_citations: List[str] = []
        vendors: List[Dict[str, Any]] = []
        issues: List[Dict[str, Any]] = []
        issue_status: List[str] = []
        for hit in hits:
            hit_source = hit.get("_source") or {}
            if not isinstance(hit_source, dict):
                continue
            hit_rrid = hit_source.get("rrid")
            citation = (
                hit_rrid.get("properCitation") if isinstance(hit_rrid, dict) else None
            )
            if citation and citation not in proper_citations:
                proper_citations.append(citation)
            for vendor in _vendors(hit_source.get("vendors")):
                if vendor not in vendors:
                    vendors.append(vendor)
            issues_block = hit_source.get("issues")
            for issue in _issues(issues_block):
                # The same issue is recorded against the vendor entry it
                # belongs to ("direct") and inherited by the sibling records
                # ("indirect"). Across the whole RRID it is one issue, so fold
                # the copies together and keep `direct` if any copy was.
                match = next(
                    (
                        existing
                        for existing in issues
                        if all(
                            existing[key] == issue[key]
                            for key in ("issue", "vendor", "catalog_number", "comments")
                        )
                    ),
                    None,
                )
                if match is None:
                    issues.append(issue)
                elif issue["direct"]:
                    match["direct"] = True
            if isinstance(issues_block, dict):
                for status in issues_block.get("status") or []:
                    if status and status not in issue_status:
                        issue_status.append(status)

        distributions = source.get("distributions") or {}
        current_urls = [
            d.get("uri")
            for d in distributions.get("current") or []
            if isinstance(d, dict) and d.get("uri")
        ]
        # A software resource often has mirror/alternate landing pages (e.g. a
        # NITRC project page beside the vendor homepage). Only "current" was
        # read, so those mirrors were dropped.
        alternate_urls = [
            d.get("uri")
            for d in distributions.get("alternate") or []
            if isinstance(d, dict) and d.get("uri")
        ]

        return {
            "status": "success",
            "data": {
                "rrid": rrid_info.get("curie") or identifier,
                "name": item.get("name"),
                "description": item.get("description"),
                "categories": _names(item.get("types")),
                # The cross-reference identifiers SciCrunch maps this RRID to --
                # Cellosaurus/BTO/CLO/EFO ids for a cell line, repository stock
                # ids for an organism, merged/duplicate RRIDs for a tool. For a
                # resolver these are the substance of the record, and every one
                # was dropped.
                "alternate_identifiers": _alternate_identifiers(
                    item.get("alternateIdentifiers")
                ),
                # Whether the resource can be obtained and under what terms
                # ("Available", "Restricted", "Free, open source"). Dropped on
                # every call although the registry curates it.
                "availability": _availability(item.get("availability")),
                "keywords": [
                    k.get("keyword")
                    for k in item.get("keywords") or []
                    if isinstance(k, dict) and k.get("keyword")
                ],
                "synonyms": _names(item.get("synonyms")),
                "proper_citation": rrid_info.get("properCitation"),
                # Every record's citation, deduplicated. The one above is a
                # single vendor's and is not the one most papers cite.
                "proper_citations": proper_citations,
                # Who supplies the resource and under which catalogue number,
                # across every record for this RRID.
                "vendors": vendors,
                # Curation issues, "Discontinued" among them -- the reason a
                # catalogue number in proper_citations may no longer be
                # orderable. Never reached the caller before.
                "issues": issues,
                "issue_status": issue_status,
                "discontinued": any(i.get("discontinued") for i in issues),
                "landing_page_urls": current_urls,
                "alternate_landing_page_urls": alternate_urls,
            },
            "metadata": {
                "rrid": rrid,
                "total_records": total,
                "returned": len(hits),
                "records_note": (
                    f"SciCrunch holds {total} records for this RRID, one per "
                    "vendor/catalogue number, each with its own proper "
                    "citation and its own curation issues. The fields above "
                    "describe the resource itself and are identical across "
                    "them; proper_citations, vendors, issues and issue_status "
                    f"are collected across all {len(hits)} records read, while "
                    "proper_citation is the first record's alone."
                )
                if total > 1
                else "SciCrunch holds one record for this RRID.",
                "note": "For antibody RRIDs (AB_ prefix), "
                "AntibodyRegistry_resolve_rrid returns richer "
                "antibody-specific fields (target, clonality, host).",
                "source": "SciCrunch Registry",
            },
        }
