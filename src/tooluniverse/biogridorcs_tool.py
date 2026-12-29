"""BioGRID-ORCS REST API tool for CRISPR loss-of-function screen data.

BioGRID-ORCS (https://orcs.thebiogrid.org) is the Open Repository of CRISPR
Screens: curated genome-wide knockout / knockdown screens with per-gene hit
calls and scores. This is distinct from the BioGRID interaction/PTM tools,
which cover protein-protein and genetic interactions. The ORCS webservice
reuses the same free BioGRID access key (BIOGRID_ACCESS_KEY).
"""

from typing import Any, Dict
import requests

from .base_tool import BaseTool
from .http_utils import redact_url_secrets
from .species_forms import TAXID, species_params
from .tool_registry import register_tool

ORCS_BASE_URL = "https://orcsws.thebiogrid.org"
_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) ToolUniverse BioGRID-ORCS"}

# BioGRID files budding yeast under a strain's taxon id, not the species'.
# Before this, a hand-written table of seven names resolved those seven and sent
# every other organism to BioGRID-ORCS verbatim as organismID, so 'rat' and
# 'Caenorhabditis elegans' -- both covered by ORCS -- went out as words.
_ORCS_TAXID = TAXID(yeast="559292")


@register_tool("BioGRIDORCSTool")
class BioGRIDORCSTool(BaseTool):
    """Wrapper over the BioGRID-ORCS REST webservice (CRISPR screens).

    One class, three operations selected via ``fields.operation`` in the JSON
    config (ToolUniverse injects it into ``arguments`` before run):
      - ``list_screens``   -> GET /screens/
      - ``get_screen``     -> GET /screen/{screen_id}/
      - ``get_gene_screens`` -> GET /gene/{gene_id}/
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        fields = tool_config.get("fields", {}) or {}
        self.operation = fields.get("operation")

    # ------------------------------------------------------------------ helpers
    def _access_key(self):
        """Return the BioGRID access key, or None if unset."""
        return self.credential("BIOGRID_ACCESS_KEY")

    @staticmethod
    def _no_key_error():
        return {
            "status": "error",
            "error": (
                "BioGRID-ORCS requires the BIOGRID_ACCESS_KEY environment "
                "variable (a free 32-character BioGRID access key, shared with "
                "the other BioGRID tools). Register for one at "
                "https://webservice.thebiogrid.org and set it as "
                "BIOGRID_ACCESS_KEY."
            ),
        }

    @staticmethod
    def _page_args(arguments: Dict[str, Any]):
        """Validate and return (start, max_, error_or_None)."""
        max_ = arguments.get("limit", 100)
        start = arguments.get("offset", 0)
        if (
            isinstance(max_, bool)
            or not isinstance(max_, int)
            or not 1 <= max_ <= 10000
        ):
            return None, None, "limit must be an integer between 1 and 10000"
        if isinstance(start, bool) or not isinstance(start, int) or start < 0:
            return None, None, "offset must be a non-negative integer"
        return start, max_, None

    def _request(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """GET an ORCS endpoint and return either parsed JSON or an error dict."""
        params = dict(params, accesskey=self._access_key(), format="json")
        url = ORCS_BASE_URL + path
        try:
            resp = requests.get(url, params=params, headers=_UA, timeout=30)
        except requests.exceptions.Timeout:
            return {"__error__": "BioGRID-ORCS request timed out after 30s"}
        except requests.exceptions.RequestException as exc:
            return {
                "__error__": f"BioGRID-ORCS request failed: {redact_url_secrets(str(exc))}"
            }

        if resp.status_code != 200:
            message = f"HTTP {resp.status_code}"
            try:
                body = resp.json()
                if isinstance(body, dict) and body.get("MESSAGE"):
                    msg = body["MESSAGE"]
                    message = "; ".join(msg) if isinstance(msg, list) else str(msg)
            except ValueError:
                if resp.text:
                    message = resp.text[:300]
            return {"__error__": f"BioGRID-ORCS error ({resp.status_code}): {message}"}

        try:
            return {"__data__": resp.json()}
        except ValueError:
            return {"__error__": "BioGRID-ORCS returned a non-JSON response"}

    def _wrap(self, result: Dict[str, Any], start: int, max_: int, extra=None):
        """Turn a raw _request result into the standard envelope with paging."""
        if "__error__" in result:
            return {"status": "error", "error": result["__error__"]}
        data = result["__data__"]
        count = len(data) if isinstance(data, (dict, list)) else 0
        has_more = count >= max_
        metadata = {
            "source": "BioGRID-ORCS",
            "record_count": count,
            "offset": start,
            "limit": max_,
            "has_more": has_more,
            "next_offset": start + count if has_more else None,
        }
        if extra:
            metadata.update(extra)
        return {"status": "success", "data": data, "metadata": metadata}

    # --------------------------------------------------------------- operations
    def _list_screens(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        start, max_, err = self._page_args(arguments)
        if err:
            return {"status": "error", "error": err}
        params = {"start": start, "max": max_}
        organism = arguments.get("organism")
        if organism not in (None, ""):
            # @species_params has already rewritten a name as a taxon id.
            params["organismID"] = organism
        source = arguments.get("source")
        if source not in (None, ""):
            params["source"] = source
        return self._wrap(self._request("/screens/", params), start, max_)

    def _get_screen(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        screen_id = arguments.get("screen_id")
        if screen_id in (None, ""):
            return {"status": "error", "error": "Missing required parameter: screen_id"}
        start, max_, err = self._page_args(arguments)
        if err:
            return {"status": "error", "error": err}
        result = self._request(f"/screen/{screen_id}/", {"start": start, "max": max_})
        return self._wrap(result, start, max_, {"screen_id": str(screen_id)})

    def _get_gene_screens(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene_id = arguments.get("gene_id")
        if gene_id in (None, ""):
            return {
                "status": "error",
                "error": (
                    "Missing required parameter: gene_id (NCBI Entrez Gene ID, "
                    "e.g. 7157 for TP53)"
                ),
            }
        start, max_, err = self._page_args(arguments)
        if err:
            return {"status": "error", "error": err}
        params = {"start": start, "max": max_}
        hits_only = arguments.get("hits_only", True)
        # "no" selects only the screens in which the gene was NOT a hit.
        params["hit"] = "yes" if hits_only else "all"
        organism = arguments.get("organism")
        if organism not in (None, ""):
            # @species_params has already rewritten a name as a taxon id.
            params["organismID"] = organism
        result = self._request(f"/gene/{gene_id}/", params)
        return self._wrap(
            result, start, max_, {"gene_id": str(gene_id), "hits_only": bool(hits_only)}
        )

    # ---------------------------------------------------------------------- run
    @species_params(organism=_ORCS_TAXID)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation") or self.operation
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}

        if not self._access_key():
            return self._no_key_error()

        handlers = {
            "list_screens": self._list_screens,
            "get_screen": self._get_screen,
            "get_gene_screens": self._get_gene_screens,
        }
        handler = handlers.get(operation)
        if handler is None:
            return {
                "status": "error",
                "error": "Unknown operation: {}. Available: {}".format(
                    operation, ", ".join(handlers)
                ),
            }
        return handler(arguments)
