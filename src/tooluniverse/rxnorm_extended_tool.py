"""
RxNorm Extended Tool

Extends the basic RxNorm drug name tool with additional endpoints from the
U.S. National Library of Medicine (NLM) RxNorm API:

  - rxnorm_get_drug_info    : comprehensive properties for a drug by name or RXCUI
  - rxnorm_get_related_drugs: branded and generic products for an ingredient RXCUI
  - rxnorm_find_rxcui       : resolve a drug name to its RXCUI(s)
  - rxnorm_get_exact_concepts: exact-name lookup that reports every matching
                              concept with its term type, never picking one

API base: https://rxnav.nlm.nih.gov/REST
No authentication required.
"""

import requests
from typing import Any, Dict, List, Optional
from .base_tool import BaseTool
from .generic_drug_name import _is_same_drug
from .tool_registry import register_tool

RXNORM_BASE = "https://rxnav.nlm.nih.gov/REST"

# An exact lookup that matches more concepts than this is reported as ambiguous
# without fetching each one's properties.
MAX_EXACT_CONCEPTS = 5

# Term-type (tty) labels used in RxNorm
TTY_LABELS = {
    "IN": "Ingredient (generic)",
    "PIN": "Precise Ingredient",
    "BN": "Brand Name",
    "SCD": "Semantic Clinical Drug (generic product)",
    "SBD": "Semantic Branded Drug",
    "GPCK": "Generic Pack",
    "BPCK": "Branded Pack",
    "SCDF": "Semantic Clinical Drug Form",
    "SBDF": "Semantic Branded Drug Form",
    "SCDC": "Semantic Drug Component",
    "MIN": "Multiple Ingredients",
    "DF": "Dose Form",
}


def _primary(drug_name: str, matches: List[Dict[str, Any]]) -> Optional[str]:
    """The concept called ``drug_name``, or the ingredient the others are salts of."""
    asked = drug_name.strip().casefold()
    named = [m for m in matches if str(m["name"]).casefold() == asked]
    if len(named) == 1:
        return named[0]["rxcui"]
    ingredients = [m for m in matches if m["tty"] == "IN"]
    if len(ingredients) == 1 and all(
        _is_same_drug(str(m["name"]), ingredients[0]["name"]) for m in matches
    ):
        return ingredients[0]["rxcui"]
    return None


@register_tool("RxNormExtendedTool")
class RxNormExtendedTool(BaseTool):
    """
    Extended RxNorm tools for drug information retrieval.

    Supports these operations:
      - find_rxcui:      Resolve a drug name to its RXCUI identifier(s)
      - get_exact_concepts: Exact-name lookup returning every matching concept
                         with its term type and suppression status
      - get_drug_info:   Fetch full properties (name, TTY, synonym) by RXCUI or name
      - get_related_drugs: List all branded and generic clinical drug products
                          that share an active ingredient
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation", "find_rxcui")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        op = self.operation
        if op == "find_rxcui":
            return self._find_rxcui(arguments)
        elif op == "get_exact_concepts":
            return self._get_exact_concepts(arguments)
        elif op == "get_drug_info":
            return self._get_drug_info(arguments)
        elif op == "get_related_drugs":
            return self._get_related_drugs(arguments)
        elif op == "get_ndc_status_history":
            return self._get_ndc_status_history(arguments)
        elif op == "get_ndc_properties":
            return self._get_ndc_properties(arguments)
        return {"status": "error", "error": f"Unknown operation: {op}"}

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _resolve_rxcui(self, arguments: Dict[str, Any]):
        """Return (rxcui_str, error_dict_or_None)."""
        rxcui = arguments.get("rxcui")
        drug_name = arguments.get("drug_name") or arguments.get("name")

        if rxcui:
            return str(rxcui).strip(), None

        if drug_name:
            url = f"{RXNORM_BASE}/rxcui.json"
            try:
                resp = requests.get(
                    url, params={"name": drug_name.strip()}, timeout=self.timeout
                )
                resp.raise_for_status()
                ids = resp.json().get("idGroup", {}).get("rxnormId", [])
                if not ids:
                    return None, {
                        "status": "error",
                        "error": f"No RXCUI found for drug name: {drug_name!r}",
                    }
                return str(ids[0]), None
            except requests.exceptions.RequestException as e:
                return None, {
                    "status": "error",
                    "error": f"RxNorm API request failed: {e}",
                }

        return None, {
            "status": "error",
            "error": "Provide either 'rxcui' or 'drug_name'.",
        }

    # ------------------------------------------------------------------
    # operations
    # ------------------------------------------------------------------

    def _find_rxcui(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Resolve a drug name to one or more RXCUIs."""
        drug_name = arguments.get("drug_name") or arguments.get("name")
        if not drug_name or not str(drug_name).strip():
            return {"status": "error", "error": "drug_name is required"}

        url = f"{RXNORM_BASE}/rxcui.json"
        try:
            resp = requests.get(
                url,
                params={"name": drug_name.strip(), "search": 2},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"RxNorm API request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"Failed to parse response: {e}"}

        rxcuis = data.get("idGroup", {}).get("rxnormId", [])
        if not rxcuis:
            return {
                "status": "success",
                "data": {"drug_name": drug_name, "rxcuis": [], "found": False},
                "metadata": {
                    "note": "No RXCUI found. Try a simpler drug name (generic, no dosage)."
                },
            }

        result = {
            "status": "success",
            "data": {
                "drug_name": drug_name,
                "rxcuis": rxcuis,
                "primary_rxcui": rxcuis[0],
                "found": True,
            },
            "metadata": {"source": "NLM RxNorm API"},
        }
        if len(rxcuis) > 1:
            # RxNorm's order says nothing: for "heparin" it is porcine heparin first.
            try:
                matches = [self._concept(rxcui) for rxcui in rxcuis]
            except (requests.exceptions.RequestException, ValueError):
                matches = []
            result["data"]["matches"] = matches
            primary = _primary(drug_name, matches)
            result["data"]["primary_rxcui"] = primary
            if primary is None:
                result["metadata"]["note"] = (
                    "RxNorm has several concepts for this name and none is chosen "
                    + ("; see matches." if matches else "(their names did not load).")
                )
        return result

    def _concept(self, rxcui: str) -> Dict[str, Any]:
        """The id, name and term type of one concept."""
        resp = requests.get(
            f"{RXNORM_BASE}/rxcui/{rxcui}/properties.json", timeout=self.timeout
        )
        resp.raise_for_status()
        concept = resp.json().get("properties") or {}
        return {"rxcui": rxcui, "name": concept.get("name"), "tty": concept.get("tty")}

    def _get_exact_concepts(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Look a name up exactly and report every concept it matches.

        ``find_rxcui`` searches with normalization and gives a single hit as
        ``primary_rxcui`` without its term type, so a misspelling resolves to a
        different string's concept ('ceftriaxon' -> ceftriaxone) and a brand
        name is indistinguishable from an ingredient ('Tylenol' is a BN).
        Callers that must know *what* a name denotes need the opposite: exact
        matching only, every match returned, the term type of each, and an
        explicit verdict rather than a choice made on their behalf.
        """
        original = arguments.get("drug_name")
        if not isinstance(original, str) or not original.strip():
            return {"status": "error", "error": "drug_name is required"}
        query = original.strip()
        data: Dict[str, Any] = {
            "input_name": original,
            "query_name": query,
            "search_mode": "exact_only",
            "all_rxcuis": [],
            "concepts": [],
            "canonical_ingredient_name": None,
            "resolution": None,
        }
        requests_made = []

        def fetch(path, params):
            url = f"{RXNORM_BASE}/{path}"
            row = {"url": url, "params": params}
            requests_made.append(row)
            resp = requests.get(url, params=params, timeout=self.timeout)
            row["status_code"] = resp.status_code
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, dict):
                raise ValueError("RxNorm returned a non-object response")
            return payload

        def metadata():
            return {"source": "NLM RxNorm API", "requests": requests_made}

        try:
            # search=0 is RxNorm's exact-match mode; allsrc=0 restricts the
            # match to active RxNorm concepts.
            payload = fetch("rxcui.json", {"name": query, "search": 0, "allsrc": 0})
            ids = (payload.get("idGroup") or {}).get("rxnormId") or []
            if not isinstance(ids, list) or not all(
                isinstance(i, str) and i.isdigit() for i in ids
            ):
                raise ValueError("RxNorm returned a malformed identifier list")
            data["all_rxcuis"] = ids
            unique = list(dict.fromkeys(ids))
            if not unique:
                data["resolution"] = "no_exact_concept"
                return {"status": "success", "data": data, "metadata": metadata()}
            if len(unique) > MAX_EXACT_CONCEPTS:
                data["resolution"] = "multiple_concepts"
                data["properties_not_retrieved"] = (
                    f"{len(unique)} concepts matched; properties are fetched for "
                    f"at most {MAX_EXACT_CONCEPTS}, and none was selected"
                )
                return {"status": "success", "data": data, "metadata": metadata()}
            for rxcui in unique:
                props = fetch(f"rxcui/{rxcui}/properties.json", {}).get("properties")
                if not isinstance(props, dict) or props.get("rxcui") != rxcui:
                    raise ValueError(
                        f"Missing or mismatched properties for RXCUI {rxcui}"
                    )
                if not all(
                    isinstance(props.get(k), str) and props[k]
                    for k in ("name", "tty", "suppress")
                ):
                    raise ValueError(f"Incomplete properties for RXCUI {rxcui}")
                data["concepts"].append(
                    {
                        **props,
                        "term_type_label": TTY_LABELS.get(props["tty"], props["tty"]),
                    }
                )
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"RxNorm API request failed: {e}",
                "data": data,
                "metadata": metadata(),
            }
        except (ValueError, TypeError) as e:
            return {
                "status": "error",
                "error": f"Failed to parse response: {e}",
                "data": data,
                "metadata": metadata(),
            }

        if len(data["concepts"]) > 1:
            data["resolution"] = "multiple_concepts"
        else:
            concept = data["concepts"][0]
            # suppress == "N" is RxNorm's marker for a concept that is neither
            # obsolete nor suppressed.
            if concept["tty"] == "IN" and concept["suppress"] == "N":
                data["resolution"] = "unique_active_IN_concept"
                data["canonical_ingredient_name"] = concept["name"]
            else:
                data["resolution"] = "requires_identity_review"
        return {"status": "success", "data": data, "metadata": metadata()}

    def _get_drug_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch comprehensive drug properties by RXCUI or drug name."""
        rxcui, err = self._resolve_rxcui(arguments)
        if err:
            return err

        url = f"{RXNORM_BASE}/rxcui/{rxcui}/properties.json"
        try:
            resp = requests.get(url, timeout=self.timeout)
            resp.raise_for_status()
            props = resp.json().get("properties", {})
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"RxNorm API request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"Failed to parse response: {e}"}

        if not props:
            return {
                "status": "error",
                "error": f"No properties found for RXCUI {rxcui}",
            }

        tty = props.get("tty", "")
        tty_label = TTY_LABELS.get(tty, tty)

        return {
            "status": "success",
            "data": {
                "rxcui": props.get("rxcui", rxcui),
                "name": props.get("name"),
                "synonym": props.get("synonym") or None,
                "term_type": tty,
                "term_type_label": tty_label,
                "language": props.get("language"),
            },
            "metadata": {"source": "NLM RxNorm API"},
        }

    def _get_related_drugs(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List branded and generic products for an ingredient RXCUI (or name)."""
        rxcui, err = self._resolve_rxcui(arguments)
        if err:
            return err

        # tty param: IN=ingredient, BN=brand name, SBD=branded drug, SCD=generic drug
        # RxNorm expects space-separated values; convert + to space so requests doesn't encode + as %2B
        tty_raw = arguments.get("tty", "IN+BN+SBD+SCD")
        tty_param = tty_raw.replace("+", " ")
        url = f"{RXNORM_BASE}/rxcui/{rxcui}/related.json"
        try:
            resp = requests.get(url, params={"tty": tty_param}, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"RxNorm API request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"Failed to parse response: {e}"}

        concept_groups = data.get("relatedGroup", {}).get("conceptGroup", []) or []
        grouped: Dict[str, list] = {}
        for group in concept_groups:
            tty = group.get("tty", "unknown")
            label = TTY_LABELS.get(tty, tty)
            props = group.get("conceptProperties") or []
            if not isinstance(props, list):
                props = [props]
            entries = [
                {
                    "rxcui": p.get("rxcui"),
                    "name": p.get("name"),
                    "synonym": p.get("synonym") or None,
                }
                for p in props
                if isinstance(p, dict)
            ]
            if entries:
                grouped[label] = entries

        total = sum(len(v) for v in grouped.values())
        return {
            "status": "success",
            "data": {
                "rxcui": rxcui,
                "related_drugs": grouped,
                "total_related": total,
            },
            "metadata": {
                "source": "NLM RxNorm API",
                "tty_filter": tty_param,
                "tty_key": {v: k for k, v in TTY_LABELS.items()},
            },
        }

    def _get_ndc_status_history(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Return active/obsolete status plus full RxCUI remapping timeline for an NDC."""
        ndc = arguments.get("ndc")
        if not ndc or not str(ndc).strip():
            return {"status": "error", "error": "ndc is required"}

        url = f"{RXNORM_BASE}/ndcstatus.json"
        try:
            resp = requests.get(
                url, params={"ndc": str(ndc).strip()}, timeout=self.timeout
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"RxNorm API request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"Failed to parse response: {e}"}

        status_block = data.get("ndcStatus") or {}
        # A well-formed NDC that RxNorm does not know still gets a block: its
        # ndc11 echoed back, status UNKNOWN and every other field empty.
        if (
            not status_block.get("ndc11")
            or str(status_block.get("status")).upper() == "UNKNOWN"
        ):
            return {
                "status": "success",
                "data": {
                    "ndc": str(ndc).strip(),
                    "found": False,
                    "ndc_status": None,
                    "ndc_history": [],
                },
                "metadata": {
                    "source": "NLM RxNorm API",
                    "note": (
                        "RxNorm does not know this NDC. Verify it (try the "
                        "11-digit form); this does not show that no such "
                        "product exists."
                    ),
                },
            }

        history_raw = status_block.get("ndcHistory") or []
        history = [
            {
                "active_rxcui": h.get("activeRxcui"),
                "original_rxcui": h.get("originalRxcui"),
                "start_date": h.get("startDate"),
                "end_date": h.get("endDate"),
            }
            for h in history_raw
            if isinstance(h, dict)
        ]

        source_list = (status_block.get("sourceList") or {}).get("sourceName") or []

        return {
            "status": "success",
            "data": {
                "ndc": str(ndc).strip(),
                "found": True,
                "ndc11": status_block.get("ndc11"),
                "status": status_block.get("status"),
                "active": status_block.get("active"),
                "rxcui": status_block.get("rxcui"),
                "concept_name": status_block.get("conceptName"),
                "concept_status": status_block.get("conceptStatus"),
                "sources": source_list,
                "ndc_history": history,
            },
            "metadata": {
                "source": "NLM RxNorm API",
                "total_history_periods": len(history),
            },
        }

    def _get_ndc_properties(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Return product/package metadata (imprint, color, labeler, SPL setid) for an NDC."""
        ndc = arguments.get("ndc")
        if not ndc or not str(ndc).strip():
            return {"status": "error", "error": "ndc is required"}

        url = f"{RXNORM_BASE}/ndcproperties.json"
        try:
            resp = requests.get(
                url, params={"id": str(ndc).strip()}, timeout=self.timeout
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"RxNorm API request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"Failed to parse response: {e}"}

        prop_items = (data.get("ndcPropertyList") or {}).get("ndcProperty") or []
        if not isinstance(prop_items, list):
            prop_items = [prop_items]
        if not prop_items:
            return {
                "status": "success",
                "data": {"ndc": str(ndc).strip(), "found": False, "products": []},
                "metadata": {
                    "source": "NLM RxNorm API",
                    "note": "No NDC properties found. Verify the NDC.",
                },
            }

        products = []
        for item in prop_items:
            if not isinstance(item, dict):
                continue
            concepts = (item.get("propertyConceptList") or {}).get(
                "propertyConcept"
            ) or []
            if not isinstance(concepts, list):
                concepts = [concepts]
            props = {
                c.get("propName"): c.get("propValue")
                for c in concepts
                if isinstance(c, dict) and c.get("propName")
            }
            packaging = (item.get("packagingList") or {}).get("packaging") or []
            if not isinstance(packaging, list):
                packaging = [packaging]
            products.append(
                {
                    "ndc_item": item.get("ndcItem"),
                    "ndc10": item.get("ndc10"),
                    "ndc9": item.get("ndc9"),
                    "rxcui": item.get("rxcui"),
                    "spl_set_id": item.get("splSetIdItem"),
                    "imprint_code": props.get("IMPRINT_CODE"),
                    "color": props.get("COLORTEXT"),
                    "shape": props.get("SHAPE"),
                    "labeler": props.get("LABELER"),
                    "marketing_category": props.get("MARKETING_CATEGORY"),
                    "anda": props.get("ANDA"),
                    "nda": props.get("NDA"),
                    "packaging": packaging,
                    "properties": props,
                }
            )

        return {
            "status": "success",
            "data": {
                "ndc": str(ndc).strip(),
                "found": True,
                "products": products,
            },
            "metadata": {
                "source": "NLM RxNorm API",
                "total_products": len(products),
            },
        }
