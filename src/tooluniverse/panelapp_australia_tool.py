"""PanelApp Australia tools for ToolUniverse.

PanelApp Australia (https://panelapp-aus.org) is the Australian Genomics
instance of Genomics England's PanelApp. It is a *separate* curated repository
of rare-disease gene panels, hosted at a different endpoint
(``https://panelapp-aus.org/api/v1/``) with its own panel IDs, its own expert
review community and panel content that does not match the Genomics England
instance (e.g. the Australian flagship panels used by the Acute Care Genomics
and Mendeliome programs). ToolUniverse's existing ``PanelApp_*`` tools query
only the Genomics England UK instance, so these tools add the Australian
repository as a distinct source.

API: https://panelapp-aus.org/api/v1/  (public, no authentication, JSON)
"""

from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

AU_BASE = "https://panelapp-aus.org/api/v1"
# PanelApp's REST API returns a fixed page_size; this bounds how many pages the
# client-side panel search will walk. ~256 panels / 100 per page = 3 pages
# today; 20 is a generous safety cap against an API change or runaway loop.
_MAX_PAGES = 20
_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
_HEADERS = {"User-Agent": _UA, "Accept": "application/json"}


@register_tool("PanelAppAustraliaTool")
class PanelAppAustraliaTool(BaseTool):
    """Multi-operation wrapper over the PanelApp Australia REST API."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = (tool_config.get("fields", {}) or {}).get("timeout", 30)

    # ---- HTTP helper -----------------------------------------------------
    def _get(self, url: str, params: Optional[Dict[str, Any]]) -> tuple:
        """Return ``(json, error_response)``; never raises."""
        try:
            resp = requests.get(
                url, params=params, headers=_HEADERS, timeout=self.timeout
            )
        except requests.exceptions.Timeout:
            return None, {
                "status": "error",
                "error": f"PanelApp Australia request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return None, {
                "status": "error",
                "error": f"PanelApp Australia request failed: {e}",
            }
        if resp.status_code == 404:
            return None, {"status": "error", "error": "Not found (HTTP 404)"}
        try:
            resp.raise_for_status()
        except requests.exceptions.HTTPError:
            return None, {
                "status": "error",
                "error": f"PanelApp Australia HTTP {resp.status_code}",
            }
        try:
            return resp.json(), None
        except ValueError:
            return None, {
                "status": "error",
                "error": "PanelApp Australia returned a non-JSON response",
            }

    # ---- dispatch --------------------------------------------------------
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required field: operation"}
        if operation == "search_panels":
            return self._search_panels(arguments)
        if operation == "get_panel":
            return self._get_panel(arguments)
        if operation == "get_gene_panels":
            return self._get_gene_panels(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    # ---- operations ------------------------------------------------------
    def _search_panels(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        search = (arguments.get("search") or "").strip()
        if not search:
            return {"status": "error", "error": "'search' is required"}
        needle = search.lower()

        panels: List[Dict[str, Any]] = []
        url: Optional[str] = f"{AU_BASE}/panels/"
        params: Optional[Dict[str, Any]] = {"format": "json"}
        for _ in range(_MAX_PAGES):
            page, err = self._get(url, params)
            if err:
                return err
            if not isinstance(page, dict):
                return {
                    "status": "error",
                    "error": "PanelApp Australia returned an unexpected panel list shape",
                }
            panels.extend(page.get("results", []) or [])
            url = page.get("next")
            params = None  # the `next` URL already carries all query params
            if not url:
                break

        def matches(panel: Dict[str, Any]) -> bool:
            disorders = panel.get("relevant_disorders") or []
            haystack = " ".join(
                [
                    str(panel.get("name") or ""),
                    str(panel.get("disease_group") or ""),
                    str(panel.get("disease_sub_group") or ""),
                    " ".join(str(d) for d in disorders),
                ]
            ).lower()
            return needle in haystack

        results = [p for p in panels if matches(p)]
        note = (
            "PanelApp Australia's /panels/ endpoint has no server-side text "
            "filter, so this matches client-side with a plain case-insensitive "
            "substring against each panel's name, disease_group, "
            "disease_sub_group and relevant_disorders. This is the Australian "
            "Genomics instance; use PanelApp_search_panels for the Genomics "
            "England (UK) instance."
        )
        if not results:
            note += (
                " No panel matched this substring. Try a shorter or alternative "
                "term, or look up a condition by its causal gene with "
                "PanelAppAustralia_get_gene_panels."
            )
        return {
            "status": "success",
            "data": {
                "count": len(results),
                "results": results,
            },
            "metadata": {
                "query": search,
                "total_panels_searched": len(panels),
                "source": "PanelApp Australia (panelapp-aus.org)",
                "note": note,
            },
        }

    def _get_panel(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        panel_id = arguments.get("panel_id")
        if panel_id is None:
            return {"status": "error", "error": "'panel_id' is required"}
        try:
            panel_id = int(panel_id)
        except (TypeError, ValueError):
            return {"status": "error", "error": "'panel_id' must be an integer"}
        data, err = self._get(f"{AU_BASE}/panels/{panel_id}/", {"format": "json"})
        if err:
            return err
        if not isinstance(data, dict) or "id" not in data:
            return {
                "status": "error",
                "error": f"PanelApp Australia returned no panel for id {panel_id}",
            }
        genes = data.get("genes") or []
        wanted = str(arguments.get("gene_symbol") or "").strip().upper()
        lowest = arguments.get("min_confidence") or 0
        selected = [
            g
            for g in genes
            if (not wanted or str(g.get("entity_name")).upper() == wanted)
            and int(g.get("confidence_level") or 0) >= int(lowest)
        ]
        limit = max(int(arguments.get("limit") or 300), 1)
        offset = max(int(arguments.get("offset") or 0), 0)
        page = selected[offset : offset + limit]
        has_more = offset + len(page) < len(selected)
        by_level: Dict[str, List[str]] = {}
        for gene in genes:
            by_level.setdefault(str(gene.get("confidence_level")), []).append(
                gene.get("entity_name")
            )
        return {
            "status": "success",
            "data": {**data, "genes": page},
            "metadata": {
                "panel_id": panel_id,
                "total_genes": len(genes),
                "matching_genes": len(selected),
                "returned_genes": len(page),
                "offset": offset,
                "has_more": has_more,
                "truncated": has_more,
                "next_offset": offset + len(page) if has_more else None,
                # Every gene of the panel, also those not on this page.
                **({} if wanted else {"all_gene_symbols_by_confidence": by_level}),
                "source": "PanelApp Australia (panelapp-aus.org)",
                "note": (
                    "Panel record as PanelApp gives it, with one page of its genes "
                    "(limit, offset). Genes carry a "
                    "confidence_level (3=green/diagnostic-grade, 2=amber, "
                    "1=red/limited), mode_of_inheritance, mode_of_pathogenicity, "
                    "penetrance, phenotypes, evidence and publications."
                ),
            },
        }

    def _get_gene_panels(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene_symbol = (arguments.get("gene_symbol") or "").strip()
        if not gene_symbol:
            return {"status": "error", "error": "'gene_symbol' is required"}
        data, err = self._get(
            f"{AU_BASE}/genes/",
            {"entity_name": gene_symbol, "format": "json"},
        )
        if err:
            return err
        if not isinstance(data, dict):
            return {
                "status": "error",
                "error": "PanelApp Australia returned an unexpected gene response shape",
            }
        results = data.get("results", []) or []
        note = (
            "Each result is one panel on which this gene is curated, with its "
            "confidence_level (3=green, 2=amber, 1=red), mode_of_inheritance and "
            "the owning panel under 'panel'. Matching is on the exact HGNC "
            "entity_name, so use the current approved gene symbol. This is the "
            "Australian Genomics instance; use PanelApp_search_genes for the "
            "Genomics England (UK) instance."
        )
        if not results:
            note += (
                f" '{gene_symbol}' is on no PanelApp Australia panel (or is not a "
                "current approved HGNC symbol)."
            )
        return {
            "status": "success",
            "data": {
                "count": data.get("count", len(results)),
                "results": results,
            },
            "metadata": {
                "gene_symbol": gene_symbol,
                "source": "PanelApp Australia (panelapp-aus.org)",
                "note": note,
            },
        }
