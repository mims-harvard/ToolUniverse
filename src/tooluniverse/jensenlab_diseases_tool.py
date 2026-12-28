# jensenlab_diseases_tool.py
"""
JensenLab DISEASES tools for ToolUniverse.

DISEASES (diseases.jensenlab.org) is the Jensen lab resource for
disease-gene associations. Its distinctive contribution, not covered by
ToolUniverse's existing DisGeNET, Open Targets or Monarch tools, is that
every association is scored across three independent evidence *channels*
and the three are kept separate rather than fused into one number:

  - textmining  : automatic co-mention mining of all of PubMed, reported
                  as a z-score of co-occurrence over what chance predicts
                  plus a 0-5 confidence score (the resource's signature
                  channel; it is the only one here that covers the whole
                  of the literature rather than a curated subset)
  - knowledge   : manually curated associations imported from databases
                  such as UniProtKB, AmyCo and MedlinePlus
  - experiments : associations from experimental data (e.g. TIGA / GWAS)

The same RESTful API (api.jensenlab.org) also backs the sibling TISSUES
(tissues.jensenlab.org) and COMPARTMENTS (compartments.jensenlab.org)
resources; only the DISEASES gene<->disease direction is wrapped here.

API: https://api.jensenlab.org  (CC BY 4.0, no authentication required)
Entity types used: 9606 = human genes (Ensembl protein / ENSP ids),
-26 = DISEASES (Disease Ontology / DOID ids, with some ICD10 ids).
"""

from typing import Any, Dict, List, Tuple

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

JENSENLAB_API_URL = "https://api.jensenlab.org"

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_CHANNEL_ENDPOINT = {
    "textmining": "Textmining",
    "knowledge": "Knowledge",
    "experiments": "Experiments",
}

# Entity type codes used by the JensenLab API.
_TYPE_HUMAN_GENE = "9606"
_TYPE_DISEASE = "-26"


def _jensen_get(
    endpoint: str, params: Dict[str, Any], timeout: int
) -> Tuple[Any, Dict[str, Any]]:
    """GET a JensenLab API endpoint returning (parsed_json, error_envelope).

    Exactly one of the two is non-None. The error envelope is the standard
    {"status": "error", ...} dict so callers never raise.
    """
    url = f"{JENSENLAB_API_URL}/{endpoint}"
    params = dict(params)
    params["format"] = "json"
    try:
        resp = requests.get(
            url, params=params, headers={"User-Agent": _UA}, timeout=timeout
        )
    except requests.exceptions.Timeout:
        return None, {
            "status": "error",
            "error": f"JensenLab request timed out after {timeout}s",
        }
    except requests.exceptions.RequestException as e:
        return None, {"status": "error", "error": f"JensenLab request failed: {e}"}

    if resp.status_code != 200:
        return None, {
            "status": "error",
            "error": f"JensenLab API returned HTTP {resp.status_code}",
        }
    try:
        payload = resp.json()
    except ValueError:
        return None, {
            "status": "error",
            "error": "JensenLab returned a non-JSON response.",
        }
    return payload, None


def _parse_association_payload(payload: Any) -> Tuple[List[Dict[str, Any]], bool]:
    """Turn the API's ``[{id: {...}, ...}, more]`` payload into (list, complete).

    The API keys each partner entity by its identifier and carries the rest
    of the fields (name, score, evidence, source, url, ...) in the value.
    We lift the identifier into an ``id`` field and keep every other field
    the API returned, so nothing is dropped. The trailing boolean says that
    MORE associations exist than were returned: true for the first 3 genes of
    DOID:10652, false for all 46 of its experiments channel.
    """
    if not (
        isinstance(payload, list)
        and len(payload) == 2
        and isinstance(payload[0], dict)
        and isinstance(payload[1], bool)
    ):
        raise ValueError("unexpected answer")
    results: List[Dict[str, Any]] = []
    for entity_id, fields in payload[0].items():
        if isinstance(fields, dict):
            record = {"id": entity_id}
            record.update(fields)
        else:
            record = {"id": entity_id, "value": fields}
        results.append(record)
    return results, not payload[1]


@register_tool("JensenLabDISEASESTool")
class JensenLabDISEASESTool(BaseTool):
    """
    Tool for querying the JensenLab DISEASES gene<->disease associations,
    dispatched by fields.operation:

      - "get_disease_genes"        : disease id  -> ranked human genes
      - "get_gene_diseases"        : gene (ENSP) -> ranked diseases
      - "search_textmining_genes"  : free-text PubMed query -> co-mentioned
                                      human genes (text-mining channel only)

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "get_disease_genes"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            if self.operation == "get_disease_genes":
                return self._get_disease_genes(arguments)
            if self.operation == "get_gene_diseases":
                return self._get_gene_diseases(arguments)
            if self.operation == "search_textmining_genes":
                return self._search_textmining_genes(arguments)
        except ValueError:
            return {
                "status": "error",
                "error": "JensenLab did not answer in its documented format, so "
                "this says nothing about which associations exist. Try again later.",
            }
        return {"status": "error", "error": f"Unknown operation: {self.operation}"}

    @staticmethod
    def _resolve_channel(arguments: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        channel = (arguments.get("channel") or "textmining").strip().lower()
        endpoint = _CHANNEL_ENDPOINT.get(channel)
        if endpoint is None:
            return "", {
                "status": "error",
                "error": (
                    f"Unknown channel '{channel}'. Choose one of: "
                    "textmining, knowledge, experiments."
                ),
            }
        return endpoint, {}

    @staticmethod
    def _limit(arguments: Dict[str, Any]) -> int:
        limit = arguments.get("limit")
        try:
            limit = int(limit) if limit is not None else 10
        except (TypeError, ValueError):
            limit = 10
        return max(1, min(limit, 1000))

    def _get_disease_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        disease_id = (arguments.get("disease_id") or "").strip()
        if not disease_id:
            return {
                "status": "error",
                "error": "disease_id is required, e.g. 'DOID:10652' (Alzheimer's disease).",
            }
        endpoint, err = self._resolve_channel(arguments)
        if err:
            return err
        limit = self._limit(arguments)
        payload, err = _jensen_get(
            endpoint,
            {
                "type1": _TYPE_DISEASE,
                "id1": disease_id,
                "type2": _TYPE_HUMAN_GENE,
                "limit": limit,
            },
            self.timeout,
        )
        if err is not None:
            return err
        results, complete = _parse_association_payload(payload)
        return {
            "status": "success",
            "data": results,
            "metadata": {
                "disease_id": disease_id,
                "channel": endpoint.lower(),
                "count": len(results),
                "complete": complete,
                "source": "JensenLab DISEASES (api.jensenlab.org)",
                "note": (
                    "An empty result can mean no association in this channel "
                    "OR an unrecognized disease_id. Genes are Ensembl protein "
                    "(ENSP) ids."
                ),
            },
        }

    def _get_gene_diseases(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        protein_id = (arguments.get("protein_id") or "").strip()
        if not protein_id:
            return {
                "status": "error",
                "error": (
                    "protein_id is required: a human Ensembl protein id, "
                    "e.g. 'ENSP00000269305' (TP53)."
                ),
            }
        endpoint, err = self._resolve_channel(arguments)
        if err:
            return err
        limit = self._limit(arguments)
        payload, err = _jensen_get(
            endpoint,
            {
                "type1": _TYPE_HUMAN_GENE,
                "id1": protein_id,
                "type2": _TYPE_DISEASE,
                "limit": limit,
            },
            self.timeout,
        )
        if err is not None:
            return err
        results, complete = _parse_association_payload(payload)
        return {
            "status": "success",
            "data": results,
            "metadata": {
                "protein_id": protein_id,
                "channel": endpoint.lower(),
                "count": len(results),
                "complete": complete,
                "source": "JensenLab DISEASES (api.jensenlab.org)",
                "note": (
                    "An empty result can mean no association in this channel "
                    "OR an unrecognized protein_id. Diseases are mostly "
                    "Disease Ontology (DOID) ids, with some ICD10 ids."
                ),
            },
        }

    def _search_textmining_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = (arguments.get("query") or "").strip()
        if not query:
            return {
                "status": "error",
                "error": (
                    "query is required: a PubMed-style text query, "
                    "e.g. 'jetlag[tiab] OR jet-lag[tiab]'."
                ),
            }
        limit = self._limit(arguments)
        payload, err = _jensen_get(
            "Textmining",
            {"query": query, "type2": _TYPE_HUMAN_GENE, "limit": limit},
            self.timeout,
        )
        if err is not None:
            return err
        results, complete = _parse_association_payload(payload)
        return {
            "status": "success",
            "data": results,
            "metadata": {
                "query": query,
                "channel": "textmining",
                "count": len(results),
                "complete": complete,
                "source": "JensenLab DISEASES (api.jensenlab.org)",
                "note": (
                    "Human genes (Ensembl protein / ENSP ids) co-mentioned "
                    "with the query across PubMed; 'foreground'/'background' "
                    "are co-mention counts and 'score' is the z-score."
                ),
            },
        }
