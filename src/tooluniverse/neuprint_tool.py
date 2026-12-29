# neuprint_tool.py
"""
neuPrint connectome query tools for ToolUniverse.

neuPrint (Janelia FlyEM) is the canonical query service for large EM
connectome reconstructions -- hemibrain, MANC (male adult nerve cord),
optic-lobe and male-CNS -- heavily cited in Drosophila and connectomics
papers. It serves neuron properties (type, instance name, status, body ID,
synapse counts, innervated brain regions) and the synaptic connectivity graph
between neurons.

API: https://neuprint.janelia.org/api (a thin REST layer over a Neo4j graph).

The metadata routes are public: ``/api/dbmeta/datasets`` lists the available
datasets and their UUIDs and brain regions, and ``/api/version`` gives the
server version. Both answer anonymously.

The data routes need a bearer token. Measured 2026-12-07: a POST to
``/api/npexplorer/findneurons`` or ``/api/custom/custom`` without a token
returns HTTP 401 ``{"message": "authentication required: neuPrint now
requires an API token for all data, including public datasets; log in at
https://neuprint.janelia.org/account to get one"}``. The token is a personal
bearer token from the signed-in account's page at
https://neuprint.janelia.org/account. NeuPrint_find_neurons and
NeuPrint_get_connectivity therefore declare NEUPRINT_TOKEN as a
``required_api_keys`` entry and are gated off until it is set, rather than
spending a call to return a 401; they send it as ``Authorization: Bearer
<token>``. NeuPrint_list_datasets and NeuPrint_get_version need no token.
"""

from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

NEUPRINT_BASE_URL = "https://neuprint.janelia.org/api"

# A desktop browser User-Agent; neuPrint's CDN front rejects some default
# library agents.
_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_TOKEN_NAME = "NEUPRINT_TOKEN"
_ACCOUNT_URL = "https://neuprint.janelia.org/account"


class _NeuPrintError(Exception):
    """A neuPrint answer that the tool reports as an error."""


def _cypher_str(value: str) -> str:
    """Escape a string literal for embedding in a Cypher query."""
    return value.replace("\\", "\\\\").replace("'", "\\'")


@register_tool("NeuPrintTool")
class NeuPrintTool(BaseTool):
    """
    Query the neuPrint EM connectome service (Janelia FlyEM).

    Operations (``fields.operation`` in the tool config):

    - ``list_datasets``: the available datasets, UUIDs and brain regions.
    - ``get_version``: the neuPrint server version.
    - ``find_neurons``: neurons in a dataset by type, name or status.
    - ``get_connectivity``: synaptic partners (upstream/downstream) of a body.

    The first two need no token. The last two query the connectivity graph and
    require a personal NEUPRINT_TOKEN (HTTP 401 otherwise); see the module
    docstring.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation", "list_datasets")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Run the configured neuPrint operation."""
        arguments = arguments or {}
        operations = {
            "list_datasets": self._list_datasets,
            "get_version": self._get_version,
            "find_neurons": self._find_neurons,
            "get_connectivity": self._get_connectivity,
        }
        handler = operations.get(self.operation)
        if handler is None:
            return {"status": "error", "error": f"Unknown operation: {self.operation}"}
        try:
            return handler(arguments)
        except _NeuPrintError as e:
            return {"status": "error", "error": str(e)}
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"neuPrint request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to neuPrint. Check network.",
            }
        except ValueError:
            return {"status": "error", "error": "neuPrint returned a non-JSON response"}
        except Exception as e:  # never raise out of run()
            return {"status": "error", "error": f"Error querying neuPrint: {e}"}

    # -- HTTP -------------------------------------------------------------

    def _headers(self, token: Optional[str] = None) -> Dict[str, str]:
        headers = {"User-Agent": _USER_AGENT, "Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _get(self, path: str) -> Any:
        """GET a public neuPrint path; raise _NeuPrintError on failure."""
        url = f"{NEUPRINT_BASE_URL}/{path.lstrip('/')}"
        response = requests.get(url, headers=self._headers(), timeout=self.timeout)
        if response.status_code >= 400:
            self._raise_http(response)
        return response.json()

    def _token(self) -> str:
        """The NEUPRINT_TOKEN credential, or an error naming it and its source."""
        token = self.credential(_TOKEN_NAME)
        if not token:
            raise _NeuPrintError(
                "neuPrint connectivity queries require a personal API token, "
                f"which is missing. Set {_TOKEN_NAME} to the bearer token from "
                f"your neuPrint account page ({_ACCOUNT_URL}). "
                "NeuPrint_list_datasets and NeuPrint_get_version need no token."
            )
        return token

    def _custom_cypher(self, cypher: str, dataset: str) -> Dict[str, Any]:
        """POST a Cypher query to /custom/custom, signed with the bearer token."""
        token = self._token()
        url = f"{NEUPRINT_BASE_URL}/custom/custom"
        body = {"cypher": cypher, "dataset": dataset}
        response = requests.post(
            url, json=body, headers=self._headers(token), timeout=self.timeout
        )
        if response.status_code >= 400:
            self._raise_http(response, authed=True)
        payload = response.json()
        if not isinstance(payload, dict) or "data" not in payload:
            raise _NeuPrintError("neuPrint returned an unexpected query result")
        return payload

    def _raise_http(self, response: requests.Response, *, authed: bool = False) -> None:
        """Raise ``_NeuPrintError`` for a >= 400 response, naming the remedy."""
        message = None
        try:
            payload = response.json()
            if isinstance(payload, dict):
                message = payload.get("message") or payload.get("error")
        except ValueError:
            pass
        text = f"neuPrint returned HTTP {response.status_code}" + (
            f": {message}" if message else ""
        )
        if response.status_code in (401, 403):
            if authed:
                text += (
                    f". neuPrint rejected the supplied {_TOKEN_NAME}: it may be "
                    f"expired or invalid. Get a fresh token at {_ACCOUNT_URL}."
                )
            else:
                text += (
                    f". This route needs a personal neuPrint API token; set "
                    f"{_TOKEN_NAME} to the bearer token from {_ACCOUNT_URL}."
                )
        raise _NeuPrintError(text)

    @staticmethod
    def _rows(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Turn a neuPrint {columns, data} result into a list of dict rows."""
        columns = payload.get("columns") or []
        rows: List[Dict[str, Any]] = []
        for record in payload.get("data") or []:
            if isinstance(record, list) and columns:
                rows.append(dict(zip(columns, record)))
            else:
                rows.append(record)
        return rows

    @staticmethod
    def _metadata(**extra: Any) -> Dict[str, Any]:
        metadata: Dict[str, Any] = {"source": "neuPrint (neuprint.janelia.org)"}
        metadata.update({k: v for k, v in extra.items() if v is not None})
        return metadata

    @staticmethod
    def _page(rows: List[Dict[str, Any]], limit: int, requested: Any):
        """Cut a limit+1 row query back to the page and say what was cut.

        Both query routes ask neuPrint for one row more than the caller's
        limit: a neuron can have hundreds of partners, and a page of exactly
        `limit` rows otherwise looks the same whether or not more exist.
        """
        has_more = len(rows) > limit
        note: Dict[str, Any] = {
            "returned": len(rows[:limit]),
            "limit": limit,
            "has_more": has_more,
            "truncated": has_more,
            "result_set_complete": not has_more,
        }
        if isinstance(requested, int) and not isinstance(requested, bool):
            if requested > limit:
                note["limit_requested"] = requested
                note["limit_capped_at"] = limit
        return rows[:limit], note

    @staticmethod
    def _limit(arguments: Dict[str, Any], default: int = 50) -> int:
        value = arguments.get("limit")
        if value is None or value == "":
            return default
        try:
            limit = int(value)
        except (TypeError, ValueError):
            raise _NeuPrintError("limit must be a positive integer")
        if isinstance(value, bool) or limit < 1:
            raise _NeuPrintError("limit must be a positive integer")
        return min(limit, 500)

    @staticmethod
    def _dataset(arguments: Dict[str, Any]) -> str:
        dataset = str(arguments.get("dataset") or "").strip()
        if not dataset:
            raise _NeuPrintError(
                "dataset is required, e.g. 'hemibrain:v1.2.1' or 'manc:v1.0'. "
                "NeuPrint_list_datasets lists the available datasets."
            )
        return dataset

    # -- keyless operations ----------------------------------------------

    def _list_datasets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """The datasets neuPrint serves, with UUIDs and brain regions."""
        payload = self._get("dbmeta/datasets")
        if not isinstance(payload, dict):
            raise _NeuPrintError("neuPrint returned an unexpected dataset list")
        rows: List[Dict[str, Any]] = []
        for name, meta in payload.items():
            meta = meta if isinstance(meta, dict) else {}
            rows.append(
                {
                    "dataset": name,
                    "uuid": meta.get("uuid"),
                    "last_modified": meta.get("last-mod"),
                    "description": meta.get("description"),
                    "info": meta.get("info"),
                    "hidden": meta.get("hidden"),
                    "ROIs": meta.get("ROIs"),
                }
            )
        return {
            "status": "success",
            "data": rows,
            "metadata": self._metadata(
                returned=len(rows),
                note="Pass a dataset name to NeuPrint_find_neurons or "
                "NeuPrint_get_connectivity.",
            ),
        }

    def _get_version(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """The neuPrint server version."""
        payload = self._get("version")
        if not isinstance(payload, dict):
            raise _NeuPrintError("neuPrint returned an unexpected version response")
        return {
            "status": "success",
            "data": {"version": payload.get("Version")},
            "metadata": self._metadata(),
        }

    # -- token-gated operations ------------------------------------------

    def _find_neurons(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Neurons in a dataset matching a type, name substring and/or status."""
        dataset = self._dataset(arguments)
        neuron_type = str(arguments.get("type") or "").strip()
        name = str(arguments.get("name") or "").strip()
        status = str(arguments.get("status") or "").strip()
        if not (neuron_type or name or status):
            raise _NeuPrintError(
                "Provide at least one of type, name or status to find neurons, "
                "e.g. type='EPG' or status='Traced'."
            )
        limit = self._limit(arguments)
        clauses: List[str] = []
        if neuron_type:
            clauses.append(f"n.type = '{_cypher_str(neuron_type)}'")
        if name:
            clauses.append(f"n.instance CONTAINS '{_cypher_str(name)}'")
        if status:
            clauses.append(f"n.status = '{_cypher_str(status)}'")
        where = " AND ".join(clauses)
        cypher = (
            "MATCH (n:Neuron) WHERE " + where + " RETURN n.bodyId AS bodyId, "
            "n.type AS type, n.instance AS instance, n.status AS status, "
            "n.pre AS pre, n.post AS post ORDER BY n.pre DESC "
            f"LIMIT {limit + 1}"
        )
        payload = self._custom_cypher(cypher, dataset)
        rows, page = self._page(self._rows(payload), limit, arguments.get("limit"))
        note = (
            "pre/post are the neuron's presynaptic/postsynaptic site counts. "
            "Pass a bodyId to NeuPrint_get_connectivity."
        )
        if page["has_more"]:
            note += (
                " More neurons match than this page holds; raise limit "
                "(max 500) or narrow type/name/status."
            )
        return {
            "status": "success",
            "data": rows,
            "metadata": self._metadata(dataset=dataset, **page, note=note),
        }

    def _get_connectivity(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Upstream and/or downstream synaptic partners of a body ID."""
        dataset = self._dataset(arguments)
        raw = arguments.get("body_id")
        if raw is None or str(raw).strip() == "":
            raise _NeuPrintError("body_id is required, e.g. 1700946756")
        try:
            body_id = int(raw)
            if isinstance(raw, bool):
                raise ValueError
        except (TypeError, ValueError):
            raise _NeuPrintError(f"body_id must be an integer body ID, not '{raw}'")
        direction = str(arguments.get("direction") or "downstream").strip().lower()
        if direction not in ("upstream", "downstream", "both"):
            raise _NeuPrintError("direction must be 'upstream', 'downstream' or 'both'")
        limit = self._limit(arguments)

        def partners(down: bool) -> List[Dict[str, Any]]:
            if down:
                match = (
                    f"MATCH (n:Neuron {{bodyId: {body_id}}})-[w:ConnectsTo]->(m:Neuron)"
                )
            else:
                match = (
                    f"MATCH (m:Neuron)-[w:ConnectsTo]->(n:Neuron {{bodyId: {body_id}}})"
                )
            cypher = (
                match + " RETURN m.bodyId AS partnerId, m.type AS type, "
                "m.instance AS instance, w.weight AS weight "
                f"ORDER BY w.weight DESC LIMIT {limit + 1}"
            )
            return self._page(
                self._rows(self._custom_cypher(cypher, dataset)),
                limit,
                arguments.get("limit"),
            )

        data: Dict[str, Any] = {"body_id": body_id}
        pages: Dict[str, Any] = {}
        if direction in ("downstream", "both"):
            data["downstream"], pages["downstream"] = partners(down=True)
        if direction in ("upstream", "both"):
            data["upstream"], pages["upstream"] = partners(down=False)
        note = (
            "weight is the number of synapses from the source to the target "
            "neuron. Downstream = targets of the body; upstream = sources "
            "onto it."
        )
        # The partners are the strongest by synapse weight, so a full page is
        # the top of a longer list: counting partners or summing weights from
        # it undercounts unless has_more is false.
        if any(page["has_more"] for page in pages.values()):
            note += (
                " This body has more partners than the page holds; the rows "
                "are the strongest by weight only. Raise limit (max 500) "
                "before counting partners or summing weights."
            )
        return {
            "status": "success",
            "data": data,
            "metadata": self._metadata(
                dataset=dataset,
                direction=direction,
                limit=limit,
                pages=pages,
                note=note,
            ),
        }
