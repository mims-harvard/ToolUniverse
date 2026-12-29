"""
RxClass Tool

Drug classification tools using the NLM RxClass API (part of RxNav):
  - get_drug_classes:    Look up ATC/EPC/MoA/VA drug classes for a drug name or RXCUI
  - get_class_members:   List drugs that belong to a given class ID
  - find_classes:        Search for drug classes by name keyword
  - get_class_hierarchy: Traverse the ATC ancestor chain / class tree for a class
  - get_disease_relations: MED-RT drug<->disease relations (may_treat, may_prevent,
                         CI_with, induces, has_PE), forward (by drug) and reverse
                         (all drugs for a disease class)

API base: https://rxnav.nlm.nih.gov/REST/rxclass
No authentication required. Free public NLM API.
"""

import re

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .generic_drug_name import retry_with_generic_name
from .tool_registry import register_tool

RXCLASS_BASE = "https://rxnav.nlm.nih.gov/REST/rxclass"
RXNORM_BASE = "https://rxnav.nlm.nih.gov/REST"

# Supported relaSource values for byDrugName endpoint
RELA_SOURCES = {
    "ATC": "WHO Anatomical Therapeutic Chemical classification",
    "FDASPL": "FDA Established Pharmacologic Class (EPC)",
    "DAILYMED": "DailyMed EPC, mechanism of action and physiologic effect",
    "MEDRT": "MED-RT mechanism of action, physiologic effect and disease relations",
    "VA": "VA Drug Classification",
    "ATCPROD": "ATC codes of drug products",
    "RXNORM": "Controlled substance schedule",
    "SNOMEDCT": "SNOMED CT disposition and structure",
    "CDC": "CDC vaccine codes",
    "FMTSME": "Former FMTSME classes",
}

# Class kinds a caller may name instead of the source that holds them.
_SOURCE_ALIASES = {
    "EPC": "FDASPL",
    "FDA": "FDASPL",
    "MOA": "DAILYMED",
    "PE": "DAILYMED",
    "MESH": "MEDRT",
}

# classType -> where RxClass keeps the members: (source, relation, term types).
_MEMBERS_OF = {
    "EPC": ("FDASPL", None, None),
    "MOA": ("DAILYMED", "has_moa", None),
    "PE": ("DAILYMED", "has_pe", None),
    "VA": ("VA", "has_vaclass", "SCD"),
}


def _source(value):
    """The relaSource a caller means, or None when there is no such source."""
    name = re.sub(r"[^A-Z]", "", str(value or "ATC").upper())
    name = _SOURCE_ALIASES.get(name, name)
    return name if name in RELA_SOURCES or name == "ALL" else None


# classGraph names its vocabularies by classType, not by the relaSource names
# the other operations take: 'source=ATC' -- the value this tool's own parameter
# description called the default -- is answered with HTTP 400. These are the
# values classGraph accepts (measured against the live endpoint).
GRAPH_SOURCES = (
    "ATC1-4",
    "CHEM",
    "DISEASE",
    "DISPOS",
    "EPC",
    "MESHPA",
    "MOA",
    "PE",
    "PK",
    "SCHEDULE",
    "STRUCT",
    "TC",
    "VA",
)

# What a caller is likely to name instead of the classType classGraph wants.
_GRAPH_ALIASES = {
    "ATC": "ATC1-4",
    "ATC14": "ATC1-4",
    "WHOATC": "ATC1-4",
    "MESH": "MESHPA",
    "FDASPL": "EPC",
    "FDA": "EPC",
    "RXNORM": "SCHEDULE",
}


def _graph_source(value):
    """The classGraph source a caller means, or None when there is no such source."""
    name = re.sub(r"[^A-Z0-9]", "", str(value or "").upper())
    name = _GRAPH_ALIASES.get(name, name)
    return name if name in GRAPH_SOURCES else None


def _no_members_note(class_id, rela_source, found_class):
    if not found_class:
        return f"RxClass has no class with id '{class_id}'."
    note = (
        f"No drug members found for {found_class.get('className')} "
        f"({found_class.get('classType')} class '{class_id}') in {rela_source}."
    )
    if found_class.get("classType") == "DISEASE":
        note += " For the drugs of a disease use RxClass_get_disease_relations."
    return note


def _unknown_source(value):
    return {
        "status": "error",
        "error": (
            f"Unknown rela_source '{value}'. Use one of: "
            + ", ".join([*RELA_SOURCES, "ALL"])
        ),
    }


class _LookupFailed(Exception):
    """A follow-up request failed; holds the answer of _api_get."""


@register_tool("RxClassTool")
class RxClassTool(BaseTool):
    """
    Drug classification via NLM RxClass API.

    Operations:
      - get_drug_classes:    Get ATC, EPC, MoA, VA drug classes for a drug
      - get_class_members:   List drugs in a specified drug class
      - find_classes:        Search drug classes by keyword
      - get_class_hierarchy: Traverse the ATC ancestor chain for a class
      - get_disease_relations: MED-RT drug<->disease relations (forward + reverse)
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "get_drug_classes"
        )

    @retry_with_generic_name
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        op = self.operation
        if op == "get_drug_classes":
            return self._get_drug_classes(arguments)
        if op == "get_class_members":
            return self._get_class_members(arguments)
        if op == "find_classes":
            return self._find_classes(arguments)
        if op == "get_class_hierarchy":
            return self._get_class_hierarchy(arguments)
        if op == "get_disease_relations":
            return self._get_disease_relations(arguments)
        return {"status": "error", "error": f"Unknown operation: {op}"}

    # ------------------------------------------------------------------
    # shared HTTP helper
    # ------------------------------------------------------------------

    def _api_get(self, url: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Shared HTTP GET with consistent RxClass error handling."""
        try:
            resp = requests.get(url, params=params, timeout=self.timeout)
            resp.raise_for_status()
            return {"ok": True, "data": resp.json()}
        except requests.exceptions.Timeout:
            return {"ok": False, "error": "RxClass API timeout", "retryable": True}
        except requests.exceptions.HTTPError as e:
            sc = e.response.status_code
            return {
                "ok": False,
                "error": f"RxClass HTTP {sc}",
                "retryable": sc in (408, 429, 500, 502, 503, 504),
            }
        except ValueError:
            ct = resp.headers.get("content-type", "")
            return {
                "ok": False,
                "error": "RxClass returned non-JSON response",
                "content_type": ct,
                "response_snippet": resp.text[:200],
                "retryable": "text/html" in ct or resp.text.lstrip().startswith("<"),
                "suggestion": "RxClass may be under maintenance. Retry in a few minutes.",
            }
        except Exception as e:
            return {"ok": False, "error": str(e), "retryable": False}

    # ------------------------------------------------------------------
    # operation: get_drug_classes
    # ------------------------------------------------------------------

    def _get_drug_classes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        drug_name = arguments.get("drug_name") or arguments.get("name")
        rxcui = arguments.get("rxcui")
        rela_source = _source(arguments.get("rela_source"))
        limit = arguments.get("limit", 20)
        offset = arguments.get("offset", 0)

        if not drug_name and not rxcui:
            return {"status": "error", "error": "Provide 'drug_name' or 'rxcui'."}

        if rela_source is None:
            return _unknown_source(arguments.get("rela_source"))

        try:
            if rxcui:
                url = f"{RXCLASS_BASE}/class/byRxcui.json"
                params: Dict[str, Any] = {"rxcui": str(rxcui).strip()}
                if rela_source != "ALL":
                    params["relaSource"] = rela_source
            else:
                url = f"{RXCLASS_BASE}/class/byDrugName.json"
                params = {"drugName": drug_name.strip()}
                if rela_source != "ALL":
                    params["relaSource"] = rela_source

            resp = requests.get(url, params=params, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": "RxClass API timeout",
                "retryable": True,
            }
        except requests.exceptions.HTTPError as e:
            sc = e.response.status_code
            return {
                "status": "error",
                "error": f"RxClass HTTP {sc}",
                "retryable": sc in (408, 429, 500, 502, 503, 504),
            }
        except ValueError:
            ct = resp.headers.get("content-type", "")
            return {
                "status": "error",
                "error": "RxClass returned non-JSON response",
                "content_type": ct,
                "response_snippet": resp.text[:200],
                "retryable": "text/html" in ct or resp.text.lstrip().startswith("<"),
                "suggestion": "RxClass may be under maintenance. Retry in a few minutes.",
            }
        except Exception as e:
            return {"status": "error", "error": str(e), "retryable": False}

        items = data.get("rxclassDrugInfoList", {}).get("rxclassDrugInfo", [])
        if not items:
            query_str = rxcui if rxcui else drug_name
            return {
                "status": "success",
                "data": [],
                "metadata": {
                    "query": query_str,
                    "rela_source": rela_source,
                    "count": 0,
                    "total_count": 0,
                    "offset": offset,
                    "limit": limit,
                    "has_more": False,
                    "next_offset": None,
                    "result_set_complete": True,
                    "note": f"No drug classes found for '{query_str}' in source '{rela_source}'. Try rela_source='ALL' or a different source.",
                },
            }

        classes = []
        seen = set()
        for item in items:
            mc = item.get("rxclassMinConceptItem", {})
            drug_mc = item.get("minConcept", {})
            class_id = mc.get("classId", "")
            # One disease can be both treated and contraindicated.
            class_key = (class_id, drug_mc.get("rxcui", ""), item.get("rela", ""))
            if class_key in seen:
                continue
            seen.add(class_key)
            classes.append(
                {
                    "classId": class_id,
                    "className": mc.get("className", ""),
                    "classType": mc.get("classType", ""),
                    "rxcui": drug_mc.get("rxcui", ""),
                    "drugName": drug_mc.get("name", ""),
                    "tty": drug_mc.get("tty", ""),
                    "rela": item.get("rela", ""),
                    "relaSource": item.get("relaSource", rela_source),
                }
            )

        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            return {"status": "error", "error": "limit must be a positive integer"}
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"status": "error", "error": "offset must be a non-negative integer"}
        total = len(classes)
        classes = classes[offset : offset + limit]
        has_more = offset + len(classes) < total

        return {
            "status": "success",
            "data": classes,
            "metadata": {
                "query": rxcui if rxcui else drug_name,
                "rela_source": rela_source,
                "count": len(classes),
                "total_count": total,
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "next_offset": offset + len(classes) if has_more else None,
                "result_set_complete": offset == 0 and len(classes) == total,
                "available_sources": list(RELA_SOURCES.keys()),
            },
        }

    def _members_in_own_source(self, params):
        """(class record, (source, ttys, members)) for a class with no members
        in the source asked for."""
        looked_up = self._api_get(
            f"{RXCLASS_BASE}/class/byId.json", {"classId": params["classId"]}
        )
        if not looked_up["ok"]:
            raise _LookupFailed(looked_up)
        concepts = (
            (looked_up.get("data") or {}).get("rxclassMinConceptList") or {}
        ).get("rxclassMinConcept") or []
        if not concepts:
            return None, None
        source, rela, ttys = _MEMBERS_OF.get(
            concepts[0].get("classType"), (None, None, None)
        )
        if not source:
            return concepts[0], None
        ttys = ttys or params["ttys"]
        query = {**params, "relaSource": source, "ttys": ttys}
        if rela:
            query["rela"] = rela
        answer = self._api_get(f"{RXCLASS_BASE}/classMembers.json", query)
        if not answer["ok"]:
            raise _LookupFailed(answer)
        members = ((answer.get("data") or {}).get("drugMemberGroup") or {}).get(
            "drugMember"
        )
        return concepts[0], (source, ttys, members) if members else None

    # ------------------------------------------------------------------
    # operation: get_class_members
    # ------------------------------------------------------------------

    def _get_class_members(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        class_id = arguments.get("class_id") or arguments.get("classId")
        rela_source = _source(arguments.get("rela_source"))
        ttys = arguments.get("ttys") or "IN"
        limit = arguments.get("limit", 50)
        offset = arguments.get("offset", 0)

        if not class_id:
            return {
                "status": "error",
                "error": "Provide 'class_id' (e.g., 'M01AE', 'N02BA').",
            }
        if rela_source in (None, "ALL"):
            return _unknown_source(arguments.get("rela_source"))
        requested_source, found_class = rela_source, None

        try:
            url = f"{RXCLASS_BASE}/classMembers.json"
            params: Dict[str, Any] = {
                "classId": str(class_id).strip(),
                "relaSource": rela_source,
                "ttys": ttys,
            }
            resp = requests.get(url, params=params, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": "RxClass API timeout",
                "retryable": True,
            }
        except requests.exceptions.HTTPError as e:
            sc = e.response.status_code
            return {
                "status": "error",
                "error": f"RxClass HTTP {sc}",
                "retryable": sc in (408, 429, 500, 502, 503, 504),
            }
        except ValueError:
            ct = resp.headers.get("content-type", "")
            return {
                "status": "error",
                "error": "RxClass returned non-JSON response",
                "content_type": ct,
                "response_snippet": resp.text[:200],
                "retryable": "text/html" in ct or resp.text.lstrip().startswith("<"),
                "suggestion": "RxClass may be under maintenance. Retry in a few minutes.",
            }
        except Exception as e:
            return {"status": "error", "error": str(e), "retryable": False}

        members = data.get("drugMemberGroup", {}).get("drugMember", [])
        if not members:
            # Members are listed only under the source that made the class.
            try:
                found_class, elsewhere = self._members_in_own_source(params)
            except _LookupFailed as e:
                failure = {k: v for k, v in e.args[0].items() if k != "ok"}
                failure["error"] = (
                    f"'{class_id}' has no members in {rela_source}, and the source "
                    f"it belongs to could not be asked: {failure['error']}"
                )
                return {"status": "error", **failure}
            if elsewhere:
                rela_source, ttys, members = elsewhere
        if not members:
            return {
                "status": "success",
                "data": [],
                "metadata": {
                    "class_id": class_id,
                    "rela_source": rela_source,
                    "count": 0,
                    "total_count": 0,
                    "offset": offset,
                    "limit": limit,
                    "has_more": False,
                    "next_offset": None,
                    "result_set_complete": True,
                    "class": found_class,
                    "note": _no_members_note(class_id, rela_source, found_class),
                },
            }

        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            return {"status": "error", "error": "limit must be a positive integer"}
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"status": "error", "error": "offset must be a non-negative integer"}

        total = len(members)
        page_members = members[offset : offset + limit]
        drugs = []
        for m in page_members:
            mc = m.get("minConcept", {})
            # RxClass states per member whether the membership is DIRECT or
            # INDIRECT -- an indirect member belongs to a descendant class, not
            # to this one -- along with the source's own id for the member
            # (M01AE07 for suprofen under M01AE). None of it was read, so the
            # two kinds of member arrived indistinguishable.
            attributes = m.get("nodeAttr")
            if isinstance(attributes, dict):
                attributes = [attributes]
            attributes = [a for a in (attributes or []) if isinstance(a, dict)]
            by_name = {
                str(a.get("attrName")): a.get("attrValue")
                for a in attributes
                if a.get("attrName")
            }
            drugs.append(
                {
                    "rxcui": mc.get("rxcui", ""),
                    "name": mc.get("name", ""),
                    "tty": mc.get("tty", ""),
                    "relation": by_name.get("Relation"),
                    "source_id": by_name.get("SourceId"),
                    "source_name": by_name.get("SourceName"),
                    "attributes": [
                        {"name": a.get("attrName"), "value": a.get("attrValue")}
                        for a in attributes
                    ],
                }
            )

        has_more = offset + len(drugs) < total
        return {
            "status": "success",
            "data": drugs,
            "metadata": {
                "class_id": class_id,
                "rela_source": rela_source,
                **(
                    {"requested_rela_source": requested_source, "class": found_class}
                    if found_class
                    else {}
                ),
                "ttys": ttys,
                "count": len(drugs),
                "total_count": total,
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "next_offset": offset + len(drugs) if has_more else None,
                "result_set_complete": offset == 0 and len(drugs) == total,
            },
        }

    # ------------------------------------------------------------------
    # operation: find_classes
    # ------------------------------------------------------------------

    def _find_classes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = arguments.get("query") or arguments.get("keyword")
        class_type = arguments.get("class_type", "")
        limit = arguments.get("limit", 20)
        offset = arguments.get("offset", 0)

        if not query:
            return {
                "status": "error",
                "error": "Provide 'query' keyword to search drug classes.",
            }

        # classSearch.json is not available in current RxClass API version.
        # Use allClasses.json and filter client-side by class name keyword.
        params: Dict[str, Any] = {}
        if class_type:
            params["classTypes"] = class_type
        try:
            resp = requests.get(
                f"{RXCLASS_BASE}/allClasses.json", params=params, timeout=self.timeout
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": "RxClass API timeout",
                "retryable": True,
            }
        except requests.exceptions.HTTPError as e:
            sc = e.response.status_code
            return {
                "status": "error",
                "error": f"RxClass HTTP {sc}",
                "retryable": sc in (408, 429, 500, 502, 503, 504),
            }
        except Exception as e:
            return {"status": "error", "error": str(e), "retryable": False}

        all_classes = data.get("rxclassMinConceptList", {}).get("rxclassMinConcept", [])
        kw = query.strip().lower()
        all_matches = [
            {
                "classId": c.get("classId", ""),
                "className": c.get("className", ""),
                "classType": c.get("classType", ""),
                # 625 of the 22,667 classes carry a link to the vocabulary
                # that defines them, e.g. http://snomed.info/id/1002243003.
                "classUrl": c.get("classUrl"),
            }
            for c in all_classes
            if kw in c.get("className", "").lower()
        ]
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            return {"status": "error", "error": "limit must be a positive integer"}
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"status": "error", "error": "offset must be a non-negative integer"}
        total = len(all_matches)
        matches = all_matches[offset : offset + limit]
        has_more = offset + len(matches) < total

        return {
            "status": "success",
            "data": matches,
            "metadata": {
                "query": query,
                "class_type": class_type or "all",
                "count": len(matches),
                "total_count": total,
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "next_offset": offset + len(matches) if has_more else None,
                "result_set_complete": offset == 0 and len(matches) == total,
            },
        }

    # ------------------------------------------------------------------
    # operation: get_class_hierarchy
    # ------------------------------------------------------------------

    def _get_class_hierarchy(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Return the ancestor chain / class tree for a class via classGraph."""
        class_id = arguments.get("class_id") or arguments.get("classId")
        source = arguments.get("source", "")
        if not class_id:
            return {
                "status": "error",
                "error": "Provide 'class_id' (e.g., 'N02BA' for salicylic acid derivatives).",
            }

        params: Dict[str, Any] = {"classId": str(class_id).strip()}
        if source:
            graph_source = _graph_source(source)
            if graph_source is None:
                return {
                    "status": "error",
                    "error": (
                        f"Unknown source '{source}' for the class graph. classGraph "
                        "names its vocabularies by class type, not by the relaSource "
                        "names the other RxClass tools take; use one of: "
                        + ", ".join(GRAPH_SOURCES)
                        + " ('ATC' is accepted as ATC1-4). Most ATC class ids need no "
                        "source at all."
                    ),
                }
            params["source"] = graph_source
            source = graph_source

        result = self._api_get(f"{RXCLASS_BASE}/classGraph.json", params)
        if not result["ok"]:
            result.pop("ok", None)
            return {"status": "error", **result}

        graph = result["data"].get("rxclassGraph", {}) or {}
        raw_nodes = graph.get("rxclassMinConceptItem", []) or []
        raw_edges = graph.get("rxclassEdge", []) or []

        if not raw_nodes:
            return {
                "status": "success",
                "data": {"nodes": [], "edges": [], "ancestor_path": []},
                "metadata": {
                    "class_id": class_id,
                    "node_count": 0,
                    "edge_count": 0,
                    "note": f"No class hierarchy found for class '{class_id}'. Verify the class ID.",
                },
            }

        nodes = [
            {
                "classId": n.get("classId", ""),
                "className": n.get("className", ""),
                "classType": n.get("classType", ""),
            }
            for n in raw_nodes
        ]
        edges = [
            {
                "child": e.get("classId1", ""),
                "rela": e.get("rela", ""),
                "parent": e.get("classId2", ""),
            }
            for e in raw_edges
        ]

        # Build an ordered ancestor path from the requested leaf up to the root
        # by following parent links from each child.
        parent_of = {e["child"]: e["parent"] for e in edges}
        name_of = {n["classId"]: n["className"] for n in nodes}
        type_of = {n["classId"]: n["classType"] for n in nodes}
        ancestor_path = []
        current = str(class_id).strip()
        visited = set()
        while current and current not in visited:
            visited.add(current)
            ancestor_path.append(
                {
                    "classId": current,
                    "className": name_of.get(current, ""),
                    "classType": type_of.get(current, ""),
                }
            )
            current = parent_of.get(current)

        return {
            "status": "success",
            "data": {
                "nodes": nodes,
                "edges": edges,
                "ancestor_path": ancestor_path,
            },
            "metadata": {
                "class_id": class_id,
                "source": source or None,
                "node_count": len(nodes),
                "edge_count": len(edges),
                "depth": len(ancestor_path),
            },
        }

    # ------------------------------------------------------------------
    # operation: get_disease_relations
    # ------------------------------------------------------------------

    def _get_disease_relations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """MED-RT drug<->disease relations (may_treat, may_prevent, CI_with, ...).

        Two directions:
          * forward (drug_name or rxcui given): which disease classes a drug relates
            to under MED-RT (via class/byDrugName or class/byRxcui).
          * reverse (class_id given): which ingredient drugs relate to a disease
            class (via classMembers with relaSource=MEDRT).
        """
        drug_name = arguments.get("drug_name") or arguments.get("name")
        rxcui = arguments.get("rxcui")
        class_id = arguments.get("class_id") or arguments.get("classId")
        rela = arguments.get("rela") or arguments.get("relas")
        ttys = arguments.get("ttys", "IN")

        if not (drug_name or rxcui or class_id):
            return {
                "status": "error",
                "error": "Provide 'drug_name'/'rxcui' (forward) or 'class_id' (reverse disease-class lookup).",
            }

        # Reverse: all drugs for a disease class
        if class_id and not (drug_name or rxcui):
            params: Dict[str, Any] = {
                "classId": str(class_id).strip(),
                "relaSource": "MEDRT",
                "ttys": ttys,
            }
            if rela:
                params["rela"] = str(rela).strip()
            result = self._api_get(f"{RXCLASS_BASE}/classMembers.json", params)
            if not result["ok"]:
                result.pop("ok", None)
                return {"status": "error", **result}

            members = (
                result["data"].get("drugMemberGroup", {}).get("drugMember", []) or []
            )
            drugs = []
            for m in members:
                mc = m.get("minConcept", {}) or {}
                # classMembers states per member whether the membership is
                # DIRECT or INDIRECT -- an INDIRECT drug relates to a DESCENDANT
                # disease class, not the one queried -- plus the source's own id
                # and a resolvable URL, all in nodeAttr. The forward
                # get_class_members operation reads these; this reverse
                # disease-relations branch did not, so a drug that may_treat a
                # subtype arrived indistinguishable from one that treats the
                # queried disease. (For MEDRT the relation type itself is the
                # query filter, echoed in `rela`, not carried per member.)
                attributes = m.get("nodeAttr")
                if isinstance(attributes, dict):
                    attributes = [attributes]
                attributes = [a for a in (attributes or []) if isinstance(a, dict)]
                by_name = {
                    str(a.get("attrName")): a.get("attrValue")
                    for a in attributes
                    if a.get("attrName")
                }
                drugs.append(
                    {
                        "rxcui": mc.get("rxcui", ""),
                        "name": mc.get("name", ""),
                        "tty": mc.get("tty", ""),
                        "rela": m.get("rela", "") or (rela or ""),
                        "relation": by_name.get("Relation"),
                        "source_id": by_name.get("SourceId"),
                        "source_name": by_name.get("SourceName"),
                        "source_url": by_name.get("SourceUrl"),
                        "attributes": [
                            {"name": a.get("attrName"), "value": a.get("attrValue")}
                            for a in attributes
                        ],
                    }
                )
            return {
                "status": "success",
                "data": drugs,
                "metadata": {
                    "direction": "reverse",
                    "class_id": class_id,
                    "rela_source": "MEDRT",
                    "rela": rela or None,
                    "ttys": ttys,
                    "count": len(drugs),
                },
            }

        # Forward: which disease classes a drug relates to
        if rxcui:
            url = f"{RXCLASS_BASE}/class/byRxcui.json"
            params = {"rxcui": str(rxcui).strip(), "relaSource": "MEDRT"}
            query_label = str(rxcui).strip()
        else:
            url = f"{RXCLASS_BASE}/class/byDrugName.json"
            params = {"drugName": drug_name.strip(), "relaSource": "MEDRT"}
            query_label = drug_name.strip()
        if rela:
            params["relas"] = str(rela).strip()

        result = self._api_get(url, params)
        if not result["ok"]:
            result.pop("ok", None)
            return {"status": "error", **result}

        items = (
            result["data"].get("rxclassDrugInfoList", {}).get("rxclassDrugInfo", [])
            or []
        )
        relations = []
        seen = set()
        for it in items:
            mc = it.get("rxclassMinConceptItem", {}) or {}
            dmc = it.get("minConcept", {}) or {}
            key = (mc.get("classId", ""), it.get("rela", ""), dmc.get("rxcui", ""))
            if key in seen:
                continue
            seen.add(key)
            relations.append(
                {
                    "classId": mc.get("classId", ""),
                    "className": mc.get("className", ""),
                    "classType": mc.get("classType", ""),
                    "rela": it.get("rela", ""),
                    "rxcui": dmc.get("rxcui", ""),
                    "drugName": dmc.get("name", ""),
                    # "albuterol sulfate" is a PIN, not the IN "albuterol",
                    # and the row did not say which kind of concept it was.
                    "tty": dmc.get("tty", ""),
                    "relaSource": it.get("relaSource", ""),
                }
            )

        return {
            "status": "success",
            "data": relations,
            "metadata": {
                "direction": "forward",
                "query": query_label,
                "rela_source": "MEDRT",
                "rela": rela or None,
                "count": len(relations),
            },
        }
