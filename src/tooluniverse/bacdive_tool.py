# bacdive_tool.py
"""
BacDive REST API tool for ToolUniverse.

BacDive (DSMZ) is the Global Core Biodata Resource for bacterial and archaeal
strain-level phenotype data: morphology, growth conditions, physiology,
isolation source, and culture collection numbers for 100k+ strains.

ToolUniverse already covers prokaryotic taxonomy (GTDB) and metagenomes
(MGnify), but nothing describes how an organism actually grows or behaves.
BacDive fills that gap, and pairs with the culture media recipes in MediaDive.

API: https://api.bacdive.dsmz.de
No authentication required for the routes used here.
"""

import re
import requests
from typing import Dict, Any, List
from .base_tool import BaseTool
from .tool_registry import register_tool

BACDIVE_BASE_URL = "https://api.bacdive.dsmz.de"


def _first(value: Any) -> Any:
    """BacDive returns either a dict or a list of dicts per section."""
    if isinstance(value, list):
        return value[0] if value else {}
    return value if isinstance(value, dict) else {}


def _collect(value: Any) -> List[Dict[str, Any]]:
    """Normalize a section into a list of dicts."""
    if isinstance(value, list):
        return [v for v in value if isinstance(v, dict)]
    return [value] if isinstance(value, dict) else []


@register_tool("BacDiveTool")
class BacDiveTool(BaseTool):
    """
    Tool for querying BacDive bacterial strain phenotype records.

    Supports listing the strains described for a species, and retrieving one
    strain's curated phenotype: taxonomy, morphology, growth temperature and
    pH, oxygen tolerance, isolation source, and risk group.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "search_by_taxon"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the BacDive API call."""
        try:
            if self.operation == "search_by_taxon":
                return self._search_by_taxon(arguments)
            elif self.operation == "get_strain":
                return self._get_strain(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"BacDive request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to BacDive. Check network.",
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {"status": "error", "error": f"BacDive returned HTTP {code}"}
        except ValueError:
            return {
                "status": "error",
                "error": "BacDive returned a non-JSON response",
            }
        except Exception as e:
            return {"status": "error", "error": f"Error querying BacDive: {str(e)}"}

    def _search_by_taxon(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List BacDive strain IDs described for a genus or species."""
        genus = arguments.get("genus")
        if not genus:
            return {
                "status": "error",
                "error": "genus is required, e.g. 'Bacillus'. "
                "Optionally add species, e.g. species='subtilis'.",
            }

        species = arguments.get("species")
        path = f"{genus.strip()}/{species.strip()}" if species else genus.strip()
        url = f"{BACDIVE_BASE_URL}/taxon/{path}"

        page = arguments.get("page", 0)
        if isinstance(page, bool) or not isinstance(page, int) or page < 0:
            return {
                "status": "error",
                "error": (
                    "page must be an integer of 0 or more "
                    "(BacDive pages are zero-based)."
                ),
            }

        response = requests.get(url, params={"page": page}, timeout=self.timeout)
        if response.status_code == 404:
            return {
                "status": "error",
                "error": f"No BacDive entries for taxon '{path}'. "
                "Check spelling and capitalization (genus is capitalized).",
            }
        if response.status_code == 400:
            return {
                "status": "error",
                "error": (
                    f"BacDive rejected page {page} for taxon '{path}'; "
                    "it is past the last page of results."
                ),
            }
        response.raise_for_status()
        raw = response.json()

        results = raw.get("results")
        strain_ids: List[Any] = []
        if isinstance(results, list):
            for item in results:
                if isinstance(item, dict):
                    strain_ids.extend(item.values())
                else:
                    strain_ids.append(item)
        elif isinstance(results, dict):
            strain_ids = list(results.values())

        limit = arguments.get("limit")
        if not isinstance(limit, int) or limit <= 0:
            limit = 25
        limit = min(limit, 100)

        def _sid(v: Any) -> Any:
            if isinstance(v, str) and "/" in v:
                return v.rstrip("/").rsplit("/", 1)[-1]
            return v

        on_page = [_sid(v) for v in strain_ids]
        ids = on_page[:limit]

        # BacDive serves the taxon index in zero-based pages of 100. Without a
        # page argument every strain past the first page was unreachable --
        # 'Bacillus subtilis' has 294 strains and only the first 100 could ever
        # be returned. ``has_more`` is true either because this page was cut by
        # ``limit`` or because BacDive offers a further page.
        has_next_page = bool(raw.get("next"))
        truncated_by_limit = len(ids) < len(on_page)

        return {
            "status": "success",
            "data": [{"bacdive_id": i} for i in ids],
            "metadata": {
                "taxon": path,
                "total_matching": raw.get("count"),
                "returned": len(ids),
                "page": page,
                "strains_on_page": len(on_page),
                "truncated_by_limit": truncated_by_limit,
                "has_more": has_next_page or truncated_by_limit,
                "next_page_number": page + 1 if has_next_page else None,
                "next_page": raw.get("next"),
                "note": (
                    "Pass a bacdive_id to BacDive_get_strain for phenotype detail. "
                    "BacDive pages this index zero-based, 100 strains per page: "
                    "raise 'limit' to see the whole page and advance 'page' to "
                    "reach the rest."
                ),
                "source": "BacDive (DSMZ)",
            },
        }

    def _resolve_collection_number(self, text: str) -> Any:
        """Turn a culture collection number into the BacDive ID it names.

        A BacDive ID is not a catalogue number. BacDive strain 962 is
        'Bacillus subtilis DSM 1088', and BacDive strain 1088 is
        'Sutcliffiella cohnii' (DSM 6356) -- so a caller holding the number
        printed on the ampoule, which is what a methods section cites, used to
        get a different organism back as a success. BacDive resolves collection
        numbers itself at /culturecollectionno/, and wants them spelled
        'PREFIX NUMBER': 'DSM1088' returns nothing where 'DSM 1088' returns
        962. Verified live 2026-12-29, including 'ATCC 6051' and 'JCM 1465'
        both resolving to strain 1172.

        Returns the BacDive ID, or an error dict the caller should return.
        """
        match = re.fullmatch(
            r"([A-Za-z][A-Za-z.\-]*)\s*[:\s]?\s*([0-9][0-9A-Za-z\-]*)", text
        )
        if not match:
            return {
                "status": "error",
                "error": (
                    f"'{text}' is neither a BacDive ID nor a culture collection "
                    "number. Give a BacDive ID (e.g. 24493) or a collection "
                    "number with its prefix (e.g. 'DSM 1088', 'ATCC 6051')."
                ),
            }
        collection_number = f"{match.group(1).upper()} {match.group(2)}"
        response = requests.get(
            f"{BACDIVE_BASE_URL}/culturecollectionno/{collection_number}",
            timeout=self.timeout,
        )
        if response.status_code == 404:
            return {
                "status": "error",
                "error": f"BacDive has no strain for collection number '{collection_number}'.",
            }
        response.raise_for_status()
        found = (response.json() or {}).get("results") or []
        if not found:
            # The endpoint answers 200 with an empty list for a number it does
            # not hold, which must not be reported as a successful lookup.
            return {
                "status": "error",
                "error": f"BacDive has no strain for collection number '{collection_number}'.",
            }
        if len(found) > 1:
            return {
                "status": "error",
                "error": (
                    f"Collection number '{collection_number}' names "
                    f"{len(found)} BacDive strains: {found}. Ask for one of "
                    "them by its BacDive ID."
                ),
            }
        return found[0]

    def _get_strain(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Retrieve one strain's curated phenotype record."""
        bacdive_id = arguments.get("bacdive_id")
        if bacdive_id is None or str(bacdive_id).strip() == "":
            return {
                "status": "error",
                "error": "bacdive_id is required, e.g. 24493. "
                "Use BacDive_search_by_taxon to find IDs for a species.",
            }

        asked_for = str(bacdive_id).strip()
        resolved_from = None
        if not asked_for.isdigit():
            resolved = self._resolve_collection_number(asked_for)
            if isinstance(resolved, dict):
                return resolved
            resolved_from = asked_for
            bacdive_id = resolved

        url = f"{BACDIVE_BASE_URL}/fetch/{str(bacdive_id).strip()}"
        response = requests.get(url, timeout=self.timeout)
        if response.status_code == 404:
            return {
                "status": "error",
                "error": f"No BacDive strain with ID '{bacdive_id}'.",
            }
        response.raise_for_status()
        raw = response.json()

        results = raw.get("results") or {}
        record = _first(list(results.values())) if results else {}
        if not record:
            return {
                "status": "error",
                "error": f"BacDive returned no record body for ID '{bacdive_id}'.",
            }

        general = _first(record.get("General"))
        taxonomy = _first(record.get("Name and taxonomic classification"))
        lpsn = _first(taxonomy.get("LPSN")) if taxonomy else {}
        morphology = _first(record.get("Morphology"))
        culture = record.get("Culture and growth conditions") or {}
        physiology = record.get("Physiology and metabolism") or {}
        isolation = (
            record.get("Isolation, sampling and environmental information") or {}
        )
        safety = _first(record.get("Safety information"))

        temperatures = [
            {
                "temperature": t.get("temperature"),
                "growth": t.get("growth"),
                "type": t.get("type"),
            }
            for t in _collect(culture.get("culture temp"))
        ]
        media = [
            {"name": m.get("name"), "growth": m.get("growth")}
            for m in _collect(culture.get("culture medium"))
        ]
        oxygen = [
            o.get("oxygen tolerance")
            for o in _collect(physiology.get("oxygen tolerance"))
        ]
        culture_ph = [
            {
                "pH": p.get("pH"),
                "ability": p.get("ability"),
                "type": p.get("type"),
                "ph_range": p.get("PH range"),
            }
            for p in _collect(culture.get("culture pH"))
        ]

        return {
            "status": "success",
            "data": {
                "bacdive_id": general.get("BacDive-ID"),
                "description": general.get("description"),
                "keywords": general.get("keywords") or [],
                "dsm_number": general.get("DSM-Number"),
                "domain": lpsn.get("domain"),
                "phylum": lpsn.get("phylum"),
                "class": lpsn.get("class"),
                "order": lpsn.get("order"),
                "family": lpsn.get("family"),
                "genus": taxonomy.get("genus"),
                "species": taxonomy.get("species"),
                "strain_designation": taxonomy.get("strain designation"),
                "type_strain": taxonomy.get("type strain"),
                "cell_morphology": _first(morphology.get("cell morphology")),
                "gram_stain": _first(morphology.get("cell morphology")).get(
                    "gram stain"
                ),
                "culture_temperatures": temperatures,
                "culture_pH": culture_ph,
                "culture_media": media,
                "oxygen_tolerance": [o for o in oxygen if o],
                "isolation_source": _first(isolation.get("isolation")).get(
                    "sample type"
                ),
                "risk_group": safety.get("biosafety level") or safety.get("Risk group"),
            },
            "metadata": {
                "bacdive_id": bacdive_id,
                "requested": asked_for,
                "resolved_from_collection_number": resolved_from,
                "sections_available": sorted(record.keys()),
                "source": "BacDive (DSMZ) — Global Core Biodata Resource",
            },
        }
