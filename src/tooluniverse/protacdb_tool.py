"""
PROTAC-DB 3.0 Tool

Provides access to PROTAC-DB 3.0 (https://cadd.zju.edu.cn/protacdb/) for querying
PROTAC (Proteolysis Targeting Chimera) compound data, including structures, targets,
E3 ligases, DC50 values, and degradation data.

API: https://cadd.zju.edu.cn/protacdb/
No authentication required. Uses Tornado CSRF session cookies.
"""

import requests
from typing import Dict, Any, Optional, List
from .base_tool import BaseTool
from .tool_registry import register_tool

PROTACDB_BASE_URL = "https://cadd.zju.edu.cn/protacdb"

# Property filter fields required by the compound search endpoint
_PROPERTY_FILTERS = [
    "molwt_min",
    "molwt_max",
    "heavyatomcount_min",
    "heavyatomcount_max",
    "ringcount_min",
    "ringcount_max",
    "xlogp3_min",
    "xlogp3_max",
    "numhacceptors_min",
    "numhacceptors_max",
    "numhdonors_min",
    "numhdonors_max",
    "numrotatablebonds_min",
    "numrotatablebonds_max",
    "tpsa_min",
    "tpsa_max",
]


# PROTAC-DB reports every potency column as a bare number. Its own interface
# labels the columns: "The degradation capacity is characterized by DC50 (nM),
# Dmax (%)" and "The binding affinities (nM) between PROTACs and targeted
# proteins" (statics/Protacdb.js). The records themselves carry no unit, so a
# caller reading dc50 = 40 for MZ1 had nothing to say whether that was 40 nM
# (it is, matching the published value) or 40 uM. The units travel with the
# answer now.
_UNITS = {
    "dc50": "nM (half-maximal degradation concentration)",
    "dmax": "percent (maximum degradation)",
    "percent_degradation": "percent (measured as percent_degradation_assay says)",
    "ic50": "nM",
    "ec50": "nM",
    "gi50": "nM",
    "gr50": "nM",
    "ed50": "nM",
    "ic50_pt": "nM (PROTAC to target protein binding affinity)",
    "ec50_pt": "nM (PROTAC to target protein binding affinity)",
    "kd_pt": "nM (PROTAC to target protein binding affinity)",
    "ic50_pe": "nM (PROTAC to E3 ligase binding affinity)",
    "ec50_pe": "nM (PROTAC to E3 ligase binding affinity)",
    "kd_pe": "nM (PROTAC to E3 ligase binding affinity)",
    "ic50_ce": "nM (affinity of one protein for the complex of PROTAC and the other)",
    "ec50_ce": "nM (affinity of one protein for the complex of PROTAC and the other)",
    "kd_ce": "nM (affinity of one protein for the complex of PROTAC and the other)",
    "molwt": "g/mol",
    "exactmolwt": "g/mol",
    "tpsa": "angstrom^2",
    "source": "unit labels from PROTAC-DB's own column headers; "
    "'n/a' means the record has no value",
}


@register_tool("ProtacDBTool")
class ProtacDBTool(BaseTool):
    """
    Tool for querying PROTAC-DB 3.0 (Zhejiang University).

    Provides access to:
    - PROTAC compound search and retrieval by target or E3 ligase
    - Compound details (SMILES, DC50, Dmax, cell lines, references)
    - Target protein information
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])

    def _get_session_with_xsrf(self):
        session = requests.Session()
        session.get(f"{PROTACDB_BASE_URL}/", timeout=30)
        return session

    def _build_files(
        self, session: requests.Session, extra: Optional[Dict] = None
    ) -> Dict:
        xsrf = session.cookies.get("_xsrf", "")
        files: Dict = {"_xsrf": (None, xsrf)}
        for f in _PROPERTY_FILTERS:
            files[f] = (None, "none")
        if extra:
            files.update({k: (None, str(v)) for k, v in extra.items()})
        return files

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}

        operation_handlers = {
            "search_protacs": self._search_protacs,
            "get_protac": self._get_protac,
            "search_targets": self._search_targets,
        }

        handler = operation_handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}",
                "available_operations": list(operation_handlers.keys()),
            }

        try:
            return handler(arguments)
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "PROTAC-DB API request timed out"}
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to PROTAC-DB API"}
        except Exception as e:
            return {"status": "error", "error": f"Operation failed: {str(e)}"}

    def _search_protacs(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        target = arguments.get("target")
        e3_ligase = arguments.get("e3_ligase")
        max_results = int(arguments.get("max_results", 50))

        if not target and not e3_ligase:
            return {
                "status": "error",
                "error": "At least one of 'target' or 'e3_ligase' is required",
            }

        # E3-ligase-only search is not supported by PROTAC-DB's API, and must
        # not be answered with a silently empty result. Only the target-search
        # endpoint carries the per-compound `e3_ligase` field; the browse
        # endpoint this path used does not return `e3_ligase` on any record and
        # ignores an e3 filter, so the former client-side filter matched nothing
        # and every e3-only query returned num_results: 0 with status: success,
        # regardless of how many such PROTACs exist (CRBN has thousands). Fail
        # loudly and point the caller at the supported query instead.
        if e3_ligase and not target:
            return {
                "status": "error",
                "error": (
                    "PROTAC-DB's API filters by E3 ligase only alongside a "
                    "target: supply 'target' together with 'e3_ligase' (e.g. "
                    "target='BRD4', e3_ligase='CRBN'). There is no endpoint that "
                    "lists every PROTAC for an E3 ligase on its own, so this "
                    "query cannot be answered and is not reported as empty. To "
                    "discover targets first, use ProtacDB_search_targets."
                ),
            }

        # Target search (optionally narrowed to one E3 ligase server-side).
        session = self._get_session_with_xsrf()
        path = f"search/target={requests.utils.quote(target, safe='')}&dataset=protac"
        if e3_ligase:
            path += f"&e3={requests.utils.quote(e3_ligase, safe='')}"
        url = f"{PROTACDB_BASE_URL}/{path}"

        requested = max(1, max_results)
        effective_rows = min(requested, 100)
        files = self._build_files(
            session,
            {
                "page": "1",
                "rows": str(effective_rows),
                "column_name": "none",
                "sort_way": "none",
            },
        )

        resp = session.post(url, files=files, timeout=60)
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"PROTAC-DB API returned status {resp.status_code}",
                "detail": resp.text[:300],
            }

        try:
            data = resp.json()
        except Exception:
            return {
                "status": "error",
                "error": "Failed to parse PROTAC-DB response as JSON",
            }

        if not isinstance(data, list) or not data:
            return {
                "status": "error",
                "error": "Unexpected response format from PROTAC-DB",
            }

        # Last element is metadata
        meta = data[-1] if isinstance(data[-1], dict) and "total" in data[-1] else {}
        compounds: List[Dict] = [item for item in data[:-1] if isinstance(item, dict)]

        # `meta["total"]` is how many PROTACs matched THIS query, not the size of
        # the database -- report it as such, and disclose both the single-page
        # cap and any clamp of max_results above 100 rather than letting a short
        # page look like the whole match set.
        returned = len(compounds)
        total_matching = meta.get("total")
        has_more = (
            isinstance(total_matching, int) and returned < total_matching
        ) or requested > effective_rows
        return {
            "status": "success",
            "data": compounds,
            "units": _UNITS,
            "returned": returned,
            "total_matching": total_matching,
            "has_more": has_more,
            "truncated": has_more,
            "result_limit": effective_rows,
            "max_results_capped": requested > effective_rows,
            # retained for backward compatibility
            "num_results": returned,
        }

    def _get_protac(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        protac_id = arguments.get("protac_id")
        if not protac_id:
            return {"status": "error", "error": "protac_id is required"}

        session = self._get_session_with_xsrf()
        xsrf = session.cookies.get("_xsrf", "")

        url = f"{PROTACDB_BASE_URL}/compound/dataset=protac&id={protac_id}"
        resp = session.post(url, files={"_xsrf": (None, xsrf)}, timeout=30)

        if resp.status_code == 200:
            try:
                record = resp.json()
                # An id the database does not have is answered 200 {"content": "no"}.
                if record == {"content": "no"}:
                    return {
                        "status": "error",
                        "error": f"PROTAC compound ID {protac_id} not found",
                    }
                return {
                    "status": "success",
                    "data": record,
                    "units": _UNITS,
                }
            except Exception:
                return {
                    "status": "error",
                    "error": "Failed to parse PROTAC-DB compound response",
                }
        elif resp.status_code == 404:
            return {
                "status": "error",
                "error": f"PROTAC compound ID {protac_id} not found",
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {resp.status_code}",
                "detail": resp.text[:300],
            }

    def _search_targets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        target_name = arguments.get("target_name")
        uniprot_id = arguments.get("uniprot_id")

        session = self._get_session_with_xsrf()
        xsrf = session.cookies.get("_xsrf", "")

        url = f"{PROTACDB_BASE_URL}/browse/target"
        resp = session.post(
            url,
            files={"_xsrf": (None, xsrf), "dataset": (None, "protac")},
            timeout=30,
        )

        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"PROTAC-DB target API returned status {resp.status_code}",
            }

        try:
            all_targets = resp.json()
        except Exception:
            return {
                "status": "error",
                "error": "Failed to parse PROTAC-DB target response",
            }

        if not isinstance(all_targets, list):
            return {"status": "error", "error": "Unexpected format for target list"}

        # Client-side filtering
        if target_name:
            filtered = [
                t
                for t in all_targets
                if target_name.upper() in str(t.get("short_target_name", "")).upper()
                or target_name.upper() in str(t.get("long_target_name", "")).upper()
                or target_name.upper() in str(t.get("short_target_name_2", "")).upper()
                or target_name.upper() in str(t.get("short_target_name_3", "")).upper()
            ]
        elif uniprot_id:
            filtered = [
                t
                for t in all_targets
                if uniprot_id.upper() in str(t.get("uniprot_id", "")).upper()
            ]
        else:
            filtered = all_targets

        return {
            "status": "success",
            "data": filtered,
            "num_results": len(filtered),
        }
