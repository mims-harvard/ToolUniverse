"""Map any disease identifier to its Open Targets record and cross-references.

Open Targets' ``mapIds`` only knows its own current ids and names: OMIM, UMLS,
MeSH, ICD-10 and retired EFO ids all come back with no hits. The Mondo mappings
served by the Monarch Initiative translate those to a Mondo id, which Open
Targets does know.
"""

import re
from typing import Any

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

_OT_URL = "https://api.platform.opentargets.org/api/v4/graphql"
_MONARCH_URL = "https://api-v3.monarchinitiative.org/v3/api/mappings"
_TIMEOUT = 30

_FIELDS = "id name dbXRefs obsoleteTerms"
_BY_ID = f"query($ids: [String!]!) {{ diseases(efoIds: $ids) {{ {_FIELDS} }} }}"
_BY_NAME = (
    "query($term: String!) { mapIds(queryTerms: [$term], entityNames: "
    f'["disease"]) {{ mappings {{ hits {{ object {{ ... on Disease {{ {_FIELDS} }} }}'
    " } } } }"
)

# Spellings people use -> the prefixes Mondo's mappings use.
_PREFIXES = {
    "mondo": ["MONDO"],
    "efo": ["EFO"],
    "hp": ["HP"],
    "omim": ["OMIM"],
    "mim": ["OMIM"],
    "umls": ["UMLS"],
    "umls_cui": ["UMLS"],
    "mesh": ["MESH"],
    "msh": ["MESH"],
    "icd10": ["ICD10CM", "ICD10WHO"],
    "icd-10": ["ICD10CM", "ICD10WHO"],
    "icd10cm": ["ICD10CM"],
    "icd-10-cm": ["ICD10CM"],
    "icd10who": ["ICD10WHO"],
    "ncit": ["NCIT"],
    "nci": ["NCIT"],
    "doid": ["DOID"],
    "orphanet": ["Orphanet"],
    "orpha": ["Orphanet"],
    "ordo": ["Orphanet"],
    "sctid": ["SCTID"],
    "snomed": ["SCTID"],
    "snomedct": ["SCTID"],
    "medgen": ["MEDGEN"],
    "icd11": ["icd11.foundation"],
    "icd11.foundation": ["icd11.foundation"],
}


def _curies(raw: str) -> list[str]:
    """The identifier in each CURIE form worth looking up; [] for a plain name."""
    text = raw.strip()
    if re.fullmatch(r"[Cc]\d{7}", text):
        return [f"UMLS:{text.upper()}"]
    if re.fullmatch(r"[Dd]\d{6,9}", text):
        return [f"MESH:{text.upper()}"]
    match = re.fullmatch(r"([A-Za-z][\w.\-]*?)\s*[:_]\s*([\w.\-]+)", text)
    if not match:
        return []
    prefix, local = match.groups()
    known = _PREFIXES.get(prefix.lower())
    if known is None:
        # Only a colon or an all-digit tail marks an identifier.
        if ":" not in text and not local.isdigit():
            return []
        return [f"{prefix}:{local}"]
    return [f"{p}:{local.upper()}" for p in known]


@register_tool("DiseaseIdMapTool")
class DiseaseIdMapTool(BaseTool):
    def _open_targets(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        response = requests.post(
            _OT_URL, json={"query": query, "variables": variables}, timeout=_TIMEOUT
        )
        response.raise_for_status()
        body = response.json()
        if body.get("errors"):
            raise ValueError(f"Open Targets: {body['errors'][0].get('message')}")
        return body["data"]

    def _by_id(self, curies: list[str]) -> list[dict[str, Any]]:
        ids = [c.replace(":", "_", 1) for c in curies]
        return self._open_targets(_BY_ID, {"ids": ids})["diseases"]

    def _mondo_ids(self, curie: str) -> list[str]:
        response = requests.get(
            _MONARCH_URL, params={"object_id": curie, "limit": 50}, timeout=_TIMEOUT
        )
        response.raise_for_status()
        found = [m["subject_id"] for m in response.json().get("items") or []]
        return list(dict.fromkeys(found))

    def run(self, arguments: dict[str, Any]) -> dict[str, Any]:
        raw = str(arguments.get("inputId") or "").strip()
        if not raw:
            return {"status": "error", "error": "inputId is required."}
        try:
            return self._map(raw)
        except (requests.RequestException, ValueError, KeyError) as exc:
            return {
                "status": "error",
                "error": f"Disease id lookup failed for '{raw}': {exc}",
            }

    def _map(self, raw: str) -> dict[str, Any]:
        curies = _curies(raw)
        note = None
        via = "Open Targets"
        if not curies:
            mappings = self._open_targets(_BY_NAME, {"term": raw})["mapIds"]["mappings"]
            diseases = [
                h["object"] for m in mappings for h in m["hits"] if h.get("object")
            ]
        else:
            diseases = self._by_id(curies)
            if not diseases:
                via = "Mondo mapping (Monarch Initiative)"
                mondo = [m for c in curies for m in self._mondo_ids(c)]
                if not mondo and curies[0].startswith("ICD10") and "." in curies[0]:
                    parents = [c.split(".")[0] for c in curies]
                    mondo = [m for c in parents for m in self._mondo_ids(c)]
                    note = (
                        f"'{raw}' has no mapping of its own; this is the disease of "
                        f"its parent code {parents[0].split(':')[1]}, which is broader."
                    )
                mondo = list(dict.fromkeys(mondo))
                if mondo:
                    diseases = self._by_id(mondo)
                    if not diseases:
                        return {
                            "status": "error",
                            "error": f"'{raw}' maps to {', '.join(mondo)}, which Open "
                            "Targets has no record for.",
                        }
        if not diseases:
            return {
                "status": "error",
                "error": (
                    f"No disease found for '{raw}' in Open Targets or in Mondo's exact "
                    "mappings. This does not mean the identifier is invalid: many "
                    "ICD-10 codes have no exact Mondo disease, and MedDRA codes are "
                    "not covered. Look the disease up by name with "
                    "OpenTargets_get_disease_ids_by_name."
                ),
            }
        hits = [{"id": d["id"], "name": d["name"], "object": d} for d in diseases]
        data = {"mapIds": {"mappings": [{"term": raw, "hits": hits}]}}
        metadata = {"resolved_with": via}
        if note:
            metadata["note"] = note
        return {"status": "success", "data": data, "metadata": metadata}
