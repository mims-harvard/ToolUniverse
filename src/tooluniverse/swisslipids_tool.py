"""
SwissLipids tool for ToolUniverse.

SwissLipids (swisslipids.org, maintained by the SIB Swiss Institute of
Bioinformatics) is a curated knowledge resource for lipids. It organises
lipids into a structural hierarchy (class -> species -> subspecies) and links
each entry to formula, monoisotopic mass, adduct m/z values (useful for
lipidomics MS), cross-references (ChEBI, HMDB, LIPID MAPS, Rhea, MetaNetX),
and reactions.

It is complementary to the existing LIPID MAPS tools — a different
organisation's independently curated lipid database, with its own hierarchy
and the adduct-m/z table that LIPID MAPS does not provide.

API: https://www.swisslipids.org/api/index.php (public, no key).
"""

import re
from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

SWISSLIPIDS_API = "https://www.swisslipids.org/api/index.php"

# SwissLipids embeds pseudo-XML markup for stereodescriptors in entity names,
# e.g. "6-(<greek>alpha</greek>-<stereo>D</stereo>-glucosaminyl)..." -- strip
# the tags but keep their text content so names stay readable.
_NAME_MARKUP_RE = re.compile(r"</?(?:greek|stereo)>")


def _clean_lipid_name(name: Optional[str]) -> Optional[str]:
    if not name:
        return name
    return _NAME_MARKUP_RE.sub("", name)


# A lipid class lists its direct children inline; cap the list and disclose the
# total so a large class does not return hundreds of rows. SwissLipids_get_children
# descends the hierarchy in full.
CHILDREN_PER_CLASSIFICATION = 50


def _classification_nodes(container: Any) -> List[Dict[str, Any]]:
    """Flatten SwissLipids parent/child containers to id/name/type rows.

    SwissLipids lists them as ``{"SLM:...": {record}}`` dicts (occasionally a
    bare list); either way the records are the dict values.
    """
    if isinstance(container, dict):
        items = list(container.values())
    elif isinstance(container, list):
        items = container
    else:
        items = []
    rows = []
    for node in items:
        if isinstance(node, dict) and node.get("entity_id"):
            rows.append(
                {
                    "entity_id": node.get("entity_id"),
                    "entity_name": _clean_lipid_name(node.get("entity_name")),
                    "entity_type": node.get("entity_type"),
                }
            )
    return rows


def _classification(node: Any) -> Optional[Dict[str, Any]]:
    """The lipid's place in the SwissLipids structural hierarchy.

    SwissLipids returns ``classification`` as a dict -- ``level_name``,
    ``parents``, ``children``, ``total_nb_children`` -- not a list. The old
    wrapper iterated it as a list, so it yielded the dict's string keys, none
    of which is a dict, and ``classification`` came back ``[]`` on every call
    although the tool's own description promises "its structural
    classification". Parse the dict into the hierarchy level, the parents and a
    capped list of children with the total disclosed.
    """
    if not isinstance(node, dict):
        return None
    parents = _classification_nodes(node.get("parents"))
    children_all = _classification_nodes(node.get("children"))
    try:
        total = int(node.get("total_nb_children"))
    except (TypeError, ValueError):
        total = len(children_all)
    total = max(total, len(children_all))
    children = children_all[:CHILDREN_PER_CLASSIFICATION]
    return {
        "level_name": node.get("level_name"),
        "parents": parents,
        "children": children,
        "children_total": total,
        "children_truncated": len(children) < total,
    }


@register_tool("SwissLipidsTool")
class SwissLipidsTool(BaseTool):
    """Search SwissLipids and retrieve lipid entries (SIB)."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout: int = tool_config.get("timeout", 30)
        self.operation: str = tool_config.get("fields", {}).get("operation", "search")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation") or self.operation
        if operation == "search":
            return self._search(arguments)
        if operation == "get_lipid":
            return self._get_lipid(arguments)
        if operation == "get_children":
            return self._get_children(arguments)
        return {
            "status": "error",
            "error": f"Unknown operation: {operation}. Supported: search, get_lipid, get_children.",
        }

    def _request(self, path: str, params: Dict[str, Any] | None = None):
        try:
            resp = requests.get(
                f"{SWISSLIPIDS_API}/{path}",
                params=params or {},
                headers={"Accept": "application/json"},
                timeout=self.timeout,
            )
        except requests.Timeout:
            return None, {
                "status": "error",
                "error": f"SwissLipids request timed out after {self.timeout}s.",
            }
        except requests.exceptions.RequestException as e:
            return None, {
                "status": "error",
                "error": f"Failed to reach SwissLipids: {str(e)}",
            }
        if resp.status_code != 200:
            return None, {
                "status": "error",
                "error": f"SwissLipids returned HTTP {resp.status_code}",
                "detail": resp.text[:300],
            }
        try:
            return resp.json(), None
        except ValueError:
            return None, {
                "status": "error",
                "error": "SwissLipids returned a non-JSON response.",
            }

    def _service_answers(self) -> bool:
        """Whether an entry known to exist can be read right now."""
        body, err = self._request("entity/SLM:000000510")
        return err is None and bool(body)

    @staticmethod
    def _service_down(err: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "status": "error",
            "error": f"{err['error']} for every entry, also for ones that exist: "
            "the SwissLipids service is failing, so this says nothing about the id. "
            "Try again later, or use the LIPID MAPS tools.",
        }

    def _search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        term = arguments.get("query") or arguments.get("term")
        if not term or not str(term).strip():
            return {
                "status": "error",
                "error": "Parameter 'query' is required (a lipid name or abbreviation, e.g. 'PC(16:0/18:1)').",
            }
        try:
            limit = max(1, min(int(arguments.get("limit", 10)), 100))
        except (TypeError, ValueError):
            return {"status": "error", "error": "Parameter 'limit' must be an integer."}
        try:
            offset = max(0, int(arguments.get("offset", 0)))
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": "Parameter 'offset' must be an integer.",
            }

        body, err = self._request("search", {"term": str(term)})
        if err:
            return err
        hits = body if isinstance(body, list) else []
        # The API's own ordering buries an exact-name match under derivative
        # entries (e.g. searching "cholesterol" returns 87 cholesteryl-ester
        # derivatives before the "cholesterol" entry itself) -- boost an exact
        # case-insensitive name match to the front so it survives truncation
        # to `limit`. Sort is stable, so relative order is otherwise unchanged.
        term_lower = str(term).strip().lower()
        hits = sorted(
            hits,
            key=lambda h: (h.get("entity_name") or "").strip().lower() != term_lower,
        )
        results = [
            {
                "entity_id": h.get("entity_id"),
                "entity_name": _clean_lipid_name(h.get("entity_name")),
                "entity_type": h.get("entity_type"),
                "classification_level": h.get("classification_level"),
            }
            for h in hits[offset : offset + limit]
        ]
        has_more = offset + len(results) < len(hits)
        return {
            "status": "success",
            "data": results,
            "metadata": {
                "source": "SwissLipids (swisslipids.org, SIB)",
                "query": str(term),
                "total_matches": len(hits),
                "returned": len(results),
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "truncated": has_more,
                "next_offset": offset + len(results) if has_more else None,
            },
        }

    def _get_lipid(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        entity_id = arguments.get("entity_id") or arguments.get("slm_id")
        if not entity_id or not str(entity_id).strip():
            return {
                "status": "error",
                "error": "Parameter 'entity_id' is required (a SwissLipids id, e.g. 'SLM:000000510').",
            }
        entity_id = str(entity_id).strip()
        if not entity_id.upper().startswith("SLM:"):
            entity_id = f"SLM:{entity_id}"

        body, err = self._request(f"entity/{entity_id}")
        if err:
            # The entity endpoint returns HTTP 500 for non-existent or malformed
            # ids, and also while the whole service is down.
            if "HTTP" in err.get("error", ""):
                if not self._service_answers():
                    return self._service_down(err)
                return {
                    "status": "error",
                    "error": f"No SwissLipids entry for '{entity_id}' (it may not exist "
                    "or the id is malformed). Find valid ids with SwissLipids_search.",
                }
            return err
        entry = body[0] if isinstance(body, list) and body else body
        if not isinstance(entry, dict) or not entry.get("entity_id"):
            return {
                "status": "error",
                "error": f"No SwissLipids entry found for {entity_id}.",
            }

        chem = entry.get("chemical_data") or {}
        struct = entry.get("structures") or {}
        if not isinstance(struct, dict):
            struct = {}
        xrefs: List[Dict[str, Any]] = [
            {"source": x.get("source"), "id": x.get("id"), "url": x.get("url")}
            for x in (entry.get("xrefs") or [])
            if x.get("id")
        ]
        synonyms = [
            s.get("name") for s in (entry.get("synonyms") or []) if s.get("name")
        ]
        reactions = entry.get("reactions")
        reaction_count = len(reactions) if isinstance(reactions, dict) else 0
        return {
            "status": "success",
            "data": {
                "entity_id": entry.get("entity_id"),
                "entity_name": _clean_lipid_name(entry.get("entity_name")),
                "entity_type": entry.get("entity_type"),
                "formula": chem.get("formula"),
                "mass": chem.get("mass"),
                "charge": chem.get("charge"),
                "adduct_mz": chem.get("mz"),
                # The molecule's own structure -- its identity, and the join to
                # ChEBI / HMDB / LIPID MAPS by structure rather than by id. The
                # sibling SwissLipids_get_children already returns inchikey;
                # get_lipid dropped all three.
                "smiles": struct.get("smiles") or None,
                "inchi": struct.get("inchi") or None,
                "inchikey": struct.get("inchikey") or None,
                "classification": _classification(entry.get("classification")),
                "synonyms": synonyms,
                "xrefs": xrefs,
                # SwissLipids curates the Rhea-linked reactions each lipid takes
                # part in. The full network is large, so disclose that it exists
                # and how many rather than returning it as the record or dropping
                # it in silence; the Rhea xref above is the entry point.
                "has_reactions": bool(entry.get("has_reactions")),
                "reaction_count": reaction_count,
            },
            "metadata": {"source": "SwissLipids (swisslipids.org, SIB)"},
        }

    def _get_children(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List the direct children of a SwissLipids hierarchy node.

        Descends the lipid structural hierarchy (category -> class -> species ->
        subspecies). The /children endpoint returns a list of single-key dicts
        ({"SLM:...": {entity record}}); this flattens them into a list of
        child entities.
        """
        entity_id = arguments.get("entity_id") or arguments.get("slm_id")
        if not entity_id or not str(entity_id).strip():
            return {
                "status": "error",
                "error": "Parameter 'entity_id' is required (a SwissLipids id, e.g. "
                "'SLM:000001193'). Find ids with SwissLipids_search.",
            }
        entity_id = str(entity_id).strip()
        if not entity_id.upper().startswith("SLM:"):
            entity_id = f"SLM:{entity_id}"

        body, err = self._request("children", {"entity_id": entity_id})
        if err:
            if "HTTP" in err.get("error", ""):
                if not self._service_answers():
                    return self._service_down(err)
                return {
                    "status": "error",
                    "error": f"No SwissLipids children for '{entity_id}' (the id may not "
                    "exist or be malformed). Find valid ids with SwissLipids_search.",
                }
            return err

        children: List[Dict[str, Any]] = []
        # /children returns a list of {"SLM:...": {record}} single-key dicts.
        records = body if isinstance(body, list) else [body]
        for item in records:
            if not isinstance(item, dict):
                continue
            for child in item.values():
                if isinstance(child, dict) and child.get("entity_id"):
                    children.append(
                        {
                            "entity_id": child.get("entity_id"),
                            "entity_name": _clean_lipid_name(child.get("entity_name")),
                            "entity_type": child.get("entity_type"),
                            "formula": child.get("formula"),
                            "mass": child.get("mass"),
                            "inchikey": child.get("inchikey"),
                        }
                    )

        return {
            "status": "success",
            "data": children,
            "metadata": {
                "source": "SwissLipids (swisslipids.org, SIB)",
                "parent_id": entity_id,
                "child_count": len(children),
            },
        }
