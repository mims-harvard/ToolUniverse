# opencravat_tool.py
"""
OpenCRAVAT (Open Custom Ranked Analysis of Variants Toolkit) API tool.

OpenCRAVAT aggregates 182+ variant annotation sources into a single query,
including ClinVar, gnomAD, SIFT, PolyPhen-2, CADD, REVEL, AlphaMissense,
SpliceAI, GERP, PhastCons, DANN, FATHMM, and many more.

API: https://run.opencravat.org/submit/annotate (single variant, no auth)
API: https://run.opencravat.org/submit/annotators (list available annotators)
"""

import json
import requests
from typing import Dict, Any, Optional
from .base_tool import BaseTool
from .tool_registry import register_tool

OPENCRAVAT_BASE_URL = "https://run.opencravat.org/submit"


def service_unavailable_error(response: Any) -> Optional[Dict[str, Any]]:
    """Report a maintenance page as a service outage, not as a parse error.

    run.opencravat.org answers every request with HTTP 302 to the Karchin lab's
    "OpenCRAVAT is down for server maintenance" page. `requests` follows the
    redirect, the HTML comes back with HTTP 200, and `resp.json()` raised, so
    the four tools in this family reported "OpenCRAVAT API error: Expecting
    value: line 1 column 1 (char 0)" -- a JSON complaint for a service that is
    simply down. Returns an error dict when the answer is not from the API, else
    None.
    """
    headers = getattr(response, "headers", None) or {}
    content_type = ""
    if isinstance(headers, dict):
        content_type = str(headers.get("content-type", "") or "")
    final_url = getattr(response, "url", "") or ""
    final_url = final_url if isinstance(final_url, str) else ""
    body = getattr(response, "text", "") or ""
    body = body[:400] if isinstance(body, str) else ""
    head = body.strip().lower()
    # Only positive evidence counts: an HTML answer, or a redirect that left the
    # API's host. An unknown content type is left to the JSON parser.
    left_the_api = bool(final_url) and "run.opencravat.org" not in final_url
    looks_like_html = (
        "text/html" in content_type.lower()
        or head.startswith("<!doctype html")
        or head.startswith("<html")
        or "<html" in head
    )
    if not (left_the_api or looks_like_html):
        return None
    down = "maintenance" in head or "down" in head
    where = f" (the request ended at {final_url})" if left_the_api else ""
    return {
        "status": "error",
        "error": (
            "OpenCRAVAT (run.opencravat.org) did not answer with annotation data: "
            + (
                "the service reports that it is down for maintenance"
                if down
                else f"the answer came back as {content_type or 'a web page'}"
            )
            + f"{where}. No variant was annotated."
        ),
        "url": final_url or OPENCRAVAT_BASE_URL,
    }


def _parse_all_mappings(raw):
    """Turn OpenCRAVAT's ``crx.all_mappings`` into structured per-transcript rows.

    The field arrives as a JSON string mapping a gene to a list of
    ``[protein_id, protein_change, consequence, transcript, coding_change]``
    tuples, e.g.::

        {"BRAF": [["A0A2U3TZI2", "p.Val640Glu", "missense_variant",
                   "ENST00000288602.11", "c.1919T>A"], ...]}

    Each row is the same variant's effect on a different transcript, so the
    protein numbering can differ from the single line crx reports.
    """
    if raw in (None, "", "{}"):
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return []
    if not isinstance(raw, dict):
        return []

    rows = []
    for gene, mappings in raw.items():
        if not isinstance(mappings, list):
            continue
        for entry in mappings:
            if not isinstance(entry, (list, tuple)):
                continue
            padded = list(entry) + [None] * (5 - len(entry))
            protein_id, protein_change, consequence, transcript, coding_change = padded[
                :5
            ]
            rows.append(
                {
                    "gene": gene,
                    "protein_id": protein_id or None,
                    "protein_change": protein_change or None,
                    "consequence": consequence or None,
                    "transcript": transcript or None,
                    "coding_change": coding_change or None,
                }
            )
    return rows


@register_tool("OpenCRAVATTool")
class OpenCRAVATTool(BaseTool):
    """
    Tool for querying OpenCRAVAT variant annotation API.

    Supports single-variant annotation with configurable annotator selection.
    No authentication required for the public annotation endpoint.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "annotate_variant"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the OpenCRAVAT API call."""
        op = self.operation
        if op == "annotate_variant":
            return self._annotate_variant(arguments)
        if op == "list_annotators":
            return self._list_annotators(arguments)
        return {"status": "error", "error": f"Unknown operation: {op}"}

    def _annotate_variant(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Annotate a single variant with multiple annotation sources."""
        chrom = arguments.get("chrom") or arguments.get("chromosome", "")
        pos = arguments.get("pos") or arguments.get("position")
        ref_base = arguments.get("ref_base") or arguments.get("ref", "")
        alt_base = arguments.get("alt_base") or arguments.get("alt", "")
        annotators = arguments.get("annotators")

        if not all([chrom, pos, ref_base, alt_base]):
            return {
                "status": "error",
                "error": "chrom, pos, ref_base, and alt_base are all required",
            }

        # Ensure chr prefix
        if not str(chrom).startswith("chr"):
            chrom = f"chr{chrom}"

        params = {
            "chrom": chrom,
            "pos": int(pos),
            "ref_base": ref_base.upper(),
            "alt_base": alt_base.upper(),
        }
        if annotators:
            params["annotators"] = annotators

        try:
            resp = requests.get(
                f"{OPENCRAVAT_BASE_URL}/annotate",
                params=params,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            unavailable = service_unavailable_error(resp)
            if unavailable:
                return unavailable
            data = resp.json()
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "OpenCRAVAT API request timed out"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"OpenCRAVAT API error: {e}"}
        except ValueError:
            return {"status": "error", "error": "Invalid JSON response from OpenCRAVAT"}

        crx = data.get("crx", {})
        result = {
            "gene": crx.get("hugo"),
            "amino_acid_change": crx.get("achange"),
            "coding_change": crx.get("cchange"),
            "consequence": crx.get("so"),
            "transcript": crx.get("transcript"),
            "coding": crx.get("coding"),
            "exon_number": crx.get("exonno"),
            # crx reports the consequence on ONE transcript; `all_mappings`
            # carries the variant's effect on every transcript it maps to, and
            # the protein numbering can differ between isoforms (BRAF
            # chr7:140753336 A>T is p.Val600Glu on one transcript and
            # p.Val640Glu on another). Reporting only crx's single line hides
            # that. Parse the per-transcript records instead of dropping them.
            "all_mappings": _parse_all_mappings(crx.get("all_mappings")),
            "chrom": crx.get("chrom", chrom),
            "pos": crx.get("pos", pos),
            "ref_base": crx.get("ref_base", ref_base),
            "alt_base": crx.get("alt_base", alt_base),
            "annotations": {},
            "module_versions": data.get("module_versions", {}),
        }

        # Collect all annotation results
        skip_keys = {"crx", "alternateAlleles", "module_versions", "originalInput"}
        for key, val in data.items():
            if key not in skip_keys and val is not None:
                result["annotations"][key] = val

        return {"status": "success", "data": result}

    def _list_annotators(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List all available annotators on the OpenCRAVAT server."""
        category = arguments.get("category")

        try:
            resp = requests.get(
                f"{OPENCRAVAT_BASE_URL}/annotators",
                timeout=self.timeout,
            )
            resp.raise_for_status()
            unavailable = service_unavailable_error(resp)
            if unavailable:
                return unavailable
            data = resp.json()
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"OpenCRAVAT API error: {e}"}
        except ValueError:
            return {"status": "error", "error": "Invalid JSON response from OpenCRAVAT"}

        annotators = []
        for name, info in data.items():
            entry = {
                "name": name,
                "title": info.get("title", ""),
                "description": info.get("description", ""),
                "type": info.get("type", ""),
            }
            if category:
                needle = category.lower()
                # The server currently reports "annotator" as the sole `type`
                # value for every module, so matching on type alone can never
                # find a specific annotator (e.g. "clinvar", "sift") -- also
                # search name/title so the filter stays useful in practice.
                haystack = " ".join(
                    (entry["type"], entry["name"], entry["title"])
                ).lower()
                if needle not in haystack:
                    continue
            annotators.append(entry)

        annotators.sort(key=lambda x: x["name"])

        return {"status": "success", "data": annotators}
