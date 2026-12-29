"""RCSB PDB Data API tools: one GraphQL query per call, built from the tool config."""

import json
from typing import Any, Dict, List, Optional

import requests

from .answer_status import with_success_status
from .base_tool import BaseTool
from .http_utils import request_with_retry, upstream_reason_suffix
from .tool_registry import register_tool

GRAPHQL_URL = "https://data.rcsb.org/graphql"
HOLDINGS_URL = "https://data.rcsb.org/rest/v1/holdings"

# input_type -> (GraphQL root field, its ID argument, what the ID names, an example)
ROOTS = {
    "entry": ("entries", "entry_ids", "PDB entry", "4HHB"),
    "polymer_entity": (
        "polymer_entities",
        "entity_ids",
        "polymer entity",
        "4HHB_1",
    ),
    "branched_entity": (
        "branched_entities",
        "entity_ids",
        "branched entity",
        "5FMB_2",
    ),
    "polymer_entity_instance": (
        "polymer_entity_instances",
        "instance_ids",
        "polymer entity instance",
        "4HHB.A",
    ),
    "assembly": ("assemblies", "assembly_ids", "assembly", "4HHB-1"),
    "chem_comp": ("chem_comps", "comp_ids", "chemical component", "ATP"),
}

# input_type -> (separator in the ID, field of the entry that lists its parts)
PARTS = {
    "polymer_entity": ("_", "polymer_entity_ids"),
    "branched_entity": ("_", "branched_entity_ids"),
    "assembly": ("-", "assembly_ids"),
}

LIGAND_PREFIX = "nonpolymer_entities.nonpolymer_comp."


def selection(paths: List[str]) -> str:
    """Turn dotted field paths into a GraphQL selection set."""
    tree: Dict[str, Any] = {"rcsb_id": {}}
    for path in paths:
        node = tree
        for part in path.split("."):
            node = node.setdefault(part, {})

    def render(node: Dict[str, Any]) -> str:
        return " ".join(
            f"{name} {{ {render(child)} }}" if child else name
            for name, child in node.items()
        )

    return render(tree)


@register_tool("RCSBTool")
class RCSBTool(BaseTool):
    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.name = tool_config.get("name")
        self.description = tool_config.get("description")
        input_type = (tool_config.get("input_type") or "entry").strip()
        self.input_type = "entry" if input_type == "entries" else input_type
        fields = tool_config.get("fields", {})
        self.search_fields = fields.get("search_fields", {})
        self.return_fields = fields.get("return_fields", [])
        self.required_params = (tool_config.get("parameter") or {}).get(
            "required"
        ) or []
        self._timeout = 60

    def _input_ids(self, params: Dict[str, Any]) -> List[str]:
        for name in list(self.search_fields) + list(self.required_params):
            value = params.get(name)
            if value is None:
                continue
            values = value if isinstance(value, list) else [value]
            return [str(v).strip().upper() for v in values if str(v).strip()]
        return []

    def _query(self, body: str) -> Dict[str, Any]:
        resp = request_with_retry(
            requests, "POST", GRAPHQL_URL, json={"query": body}, timeout=self._timeout
        )
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}{upstream_reason_suffix(resp)}")
        payload = resp.json()
        if payload.get("errors"):
            raise RuntimeError(
                "; ".join(str(e.get("message", e)) for e in payload["errors"])
            )
        return payload.get("data") or {}

    def _fetch(self, input_type: str, ids: List[str], paths: List[str]) -> List[dict]:
        root, argument, _, _ = ROOTS[input_type]
        data = self._query(
            f"{{ {root}({argument}: {json.dumps(ids)}) {{ {selection(paths)} }} }}"
        )
        return [row for row in data.get(root) or [] if row]

    def _why_missing(self, input_id: str) -> str:
        """Say what is wrong with an ID the API returned nothing for."""
        _, _, label, example = ROOTS[self.input_type]
        message = f"RCSB PDB has no {label} '{input_id}'"
        if self.input_type == "chem_comp":
            return f"{message}. Expected a component ID such as '{example}'."

        entry_id = input_id
        for separator in "._-":
            entry_id = entry_id.split(separator)[0]
        try:
            if self.input_type != "entry":
                hint = self._parts_of_entry(entry_id)
                if hint:
                    return f"{message}. {hint}"
            resp = requests.get(f"{HOLDINGS_URL}/removed/{entry_id}", timeout=20)
            if resp.status_code == 200:
                removed = resp.json().get("rcsb_repository_holdings_removed") or {}
                newer = ", ".join(removed.get("id_codes_replaced_by") or [])
                return (
                    f"{message}: entry {entry_id} was withdrawn from the PDB"
                    f" on {str(removed.get('remove_date'))[:10]}"
                    + (f" and replaced by {newer}." if newer else ".")
                )
        except (requests.RequestException, RuntimeError, ValueError, AttributeError):
            pass
        return f"{message}. Expected an ID such as '{example}'."

    def _parts_of_entry(self, entry_id: str) -> Optional[str]:
        if self.input_type == "polymer_entity_instance":
            path = "polymer_entities.rcsb_polymer_entity_container_identifiers.asym_ids"
            rows = self._fetch("entry", [entry_id], [path])
            if not rows:
                return None
            ids = [
                f"{entry_id}.{asym}"
                for entity in rows[0].get("polymer_entities") or []
                for asym in entity["rcsb_polymer_entity_container_identifiers"][
                    "asym_ids"
                ]
                or []
            ]
        else:
            separator, field = PARTS[self.input_type]
            rows = self._fetch(
                "entry", [entry_id], [f"rcsb_entry_container_identifiers.{field}"]
            )
            if not rows:
                return None
            found = rows[0]["rcsb_entry_container_identifiers"].get(field) or []
            ids = [f"{entry_id}{separator}{part}" for part in found]
        label = ROOTS[self.input_type][2]
        if not ids:
            return f"Entry {entry_id} has none."
        shown = ", ".join(ids[:20]) + (f" (of {len(ids)})" if len(ids) > 20 else "")
        return f"IDs of that kind ({label}) in entry {entry_id}: {shown}."

    def run(self, params: Dict[str, Any]) -> Dict[str, Any]:
        ids = self._input_ids(params)
        if not ids:
            names = ", ".join(self.required_params) or "an ID"
            return {"status": "error", "error": f"Missing required parameter: {names}"}
        try:
            input_type = self.input_type
            rows = self._fetch(input_type, ids, self.return_fields)
            if not rows and all(
                path.startswith(LIGAND_PREFIX) for path in self.return_fields
            ):
                # These tools read the ligands of an entry; a component ID names one.
                rows = self._fetch(
                    "chem_comp",
                    ids,
                    [path[len(LIGAND_PREFIX) :] for path in self.return_fields],
                )
                if rows:
                    input_type = "chem_comp"
            if not rows:
                return {
                    "status": "error",
                    "error": " ".join(self._why_missing(i) for i in ids[:5]),
                }
        except requests.RequestException as e:
            return {"status": "error", "error": f"RCSB PDB request failed: {e}"}
        except (RuntimeError, ValueError) as e:
            return {"status": "error", "error": f"RCSB PDB query failed: {e}"}

        result: Dict[str, Any] = {"data": {ROOTS[input_type][0]: rows}}
        if len(rows) < len(set(ids)):
            # An entry can be asked for by its extended ID (pdb_00004hhb).
            answered = {str(row.get("rcsb_id", "")).upper() for row in rows}
            missing = [i for i in ids if i not in answered and i[-4:] not in answered]
            if missing:
                result["not_found"] = missing
        return with_success_status(result)
