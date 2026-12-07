"""Open Reaction Database (ORD) tools for ToolUniverse.

The Open Reaction Database (https://open-reaction-database.org) is an open,
community-curated corpus of *organic synthesis* reactions - real experimental
procedures with their inputs, roles (reactant / reagent / solvent / catalyst),
conditions, and outcomes. It is distinct from the biochemical/metabolic
reaction resources already in ToolUniverse (Rhea, KEGG, MetaCyc, MetaNetX,
BiGG, Reactome), which describe enzyme-catalysed metabolism rather than bench
synthesis.

This module wraps the project's public, hosted JSON query API (FastAPI backend
served under https://open-reaction-database.org/api). No API key is required.

Two operations, dispatched by the ``fields.operation`` JSON config value, are
exposed - both chosen because they return clean JSON *reliably* within the
30s budget:

  * ``list_datasets``             GET  /api/datasets
        Browse every dataset in the open corpus (id, name, description,
        reaction count).

  * ``find_reactions_by_compound`` POST /api/search
        Find reactions that contain a given compound in a given role, matched
        structurally (``same_compound``), and return their ORD reaction IDs.

Deliberately NOT wrapped, and why:
  * GET /api/reactions/{id} returns the full reaction record as base64
    protobuf (``binpb``) plus role-unlabelled MDL molblocks - it is not clean,
    agent-readable JSON, so it is left to the ORD web client / ord-schema.
  * POST /api/download returns gzipped protobuf (bulk export).
  * POST /api/ask (natural-language query) is LLM-backed and was observed to
    exceed the 30s budget on non-trivial questions, so it is not exposed.
  * Substructure (SMARTS) search over the corpus can time out (>30s); only
    reliable exact-structure (``same_compound``) matching is exposed here.

Full reaction detail for any returned reaction ID can be viewed at
``https://open-reaction-database.org/client/id/{reaction_id}``.
"""

from typing import Any, Dict

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

_BASE_URL = "https://open-reaction-database.org/api"
_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
_VIEWER = "https://open-reaction-database.org/client/id/{reaction_id}"

# Reaction roles handled by this tool. Input-side roles are searched under
# ``inputs.components``; PRODUCT is searched under ``outcomes.products``.
_INPUT_ROLES = {"REACTANT", "REAGENT", "SOLVENT", "CATALYST", "INTERNAL_STANDARD"}
_ALL_ROLES = _INPUT_ROLES | {"PRODUCT"}


@register_tool("ORDReactionsTool")
class ORDReactionsTool(BaseTool):
    """Query the Open Reaction Database public JSON API."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.operation = fields.get("operation", "list_datasets")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation") or self.operation
        if operation == "list_datasets":
            return self._list_datasets()
        if operation == "find_reactions_by_compound":
            return self._find_reactions_by_compound(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    # ------------------------------------------------------------------ #

    def _get(self, path: str):
        return requests.get(
            f"{_BASE_URL}{path}",
            headers={"User-Agent": _UA},
            timeout=self.timeout,
        )

    def _post(self, path: str, body: Dict[str, Any]):
        return requests.post(
            f"{_BASE_URL}{path}",
            headers={"User-Agent": _UA, "Content-Type": "application/json"},
            json=body,
            timeout=self.timeout,
        )

    def _list_datasets(self) -> Dict[str, Any]:
        try:
            resp = self._get("/datasets")
            resp.raise_for_status()
            datasets = resp.json()
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.HTTPError as exc:
            return {
                "status": "error",
                "error": f"HTTP {exc.response.status_code} from ORD /datasets",
            }
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "error": str(exc)}

        if not isinstance(datasets, list):
            return {"status": "error", "error": "Unexpected response shape from ORD"}
        return {
            "status": "success",
            "data": {"count": len(datasets), "datasets": datasets},
        }

    def _find_reactions_by_compound(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        name = arguments.get("name")
        smiles = arguments.get("smiles")
        if not name and not smiles:
            return {
                "status": "error",
                "error": "Provide either 'name' (compound name) or 'smiles'.",
            }
        if name and smiles:
            return {
                "status": "error",
                "error": "Provide only one of 'name' or 'smiles', not both.",
            }

        role = arguments.get("role")
        if role is not None:
            role = str(role).upper()
            if role not in _ALL_ROLES:
                return {
                    "status": "error",
                    "error": f"Unknown role '{role}'. Allowed: {sorted(_ALL_ROLES)}.",
                }

        same_compound = {
            "op": "same_compound",
            "path": "smiles",
            "smiles": smiles if smiles else None,
            "compound": name if name else None,
        }

        if role == "PRODUCT":
            where = {
                "op": "exists",
                "path": "outcomes.products",
                "where": same_compound,
            }
        elif role in _INPUT_ROLES:
            where = {
                "op": "exists",
                "path": "inputs.components",
                "where": {
                    "op": "and",
                    "clauses": [
                        {
                            "op": "eq",
                            "path": "reaction_role",
                            "value": {"literal": role},
                        },
                        same_compound,
                    ],
                },
            }
        else:  # role is None -> any input component
            where = {
                "op": "exists",
                "path": "inputs.components",
                "where": same_compound,
            }

        query: Dict[str, Any] = {"where": where}
        limit = arguments.get("limit")
        if limit is not None:
            try:
                limit = int(limit)
            except (TypeError, ValueError):
                return {"status": "error", "error": "'limit' must be an integer."}
            if limit < 1 or limit > 1000:
                return {
                    "status": "error",
                    "error": "'limit' must be between 1 and 1000.",
                }
            query["limit"] = limit

        try:
            resp = self._post("/search", {"query": query})
            if resp.status_code == 422:
                detail = resp.json().get("detail")
                return {"status": "error", "error": f"ORD rejected the query: {detail}"}
            resp.raise_for_status()
            result = resp.json()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": (
                    f"Timeout after {self.timeout}s. ORD structure search can be slow; "
                    "try an exact compound and a specific role."
                ),
            }
        except requests.exceptions.HTTPError as exc:
            return {
                "status": "error",
                "error": f"HTTP {exc.response.status_code} from ORD /search",
            }
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "error": str(exc)}

        reaction_ids = (
            result.get("reaction_ids", []) if isinstance(result, dict) else []
        )
        return {
            "status": "success",
            "data": {
                "count": len(reaction_ids),
                "reaction_ids": reaction_ids,
                "truncated": bool(result.get("truncated"))
                if isinstance(result, dict)
                else False,
                "viewer_url_template": _VIEWER,
            },
        }
