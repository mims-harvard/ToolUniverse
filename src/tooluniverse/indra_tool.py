"""
INDRA DB API tool for ToolUniverse.

INDRA (Integrated Network and Dynamical Reasoning Assembler) provides
literature-mined biological statements about molecular interactions,
regulatory relationships, and modifications extracted from PubMed articles.

API: https://db.indra.bio
No authentication required.
"""

import requests
from typing import Dict, Any, List
from .base_tool import BaseTool
from .tool_registry import register_tool

INDRA_DB_URL = "https://db.indra.bio"


@register_tool("INDRADBTool")
class INDRADBTool(BaseTool):
    """
    Tool for querying the INDRA Database of biological statements.

    Provides literature-mined statements about:
    - Activation / Inhibition relationships
    - Phosphorylation and other modifications
    - Complex formation
    - Increase/Decrease Amount
    Each statement includes evidence with source text and PubMed IDs.
    """

    # Valid INDRA statement types
    STATEMENT_TYPES = [
        "Activation",
        "Inhibition",
        "Phosphorylation",
        "Dephosphorylation",
        "Ubiquitination",
        "Deubiquitination",
        "Acetylation",
        "Deacetylation",
        "IncreaseAmount",
        "DecreaseAmount",
        "Complex",
        "Translocation",
        "Autophosphorylation",
    ]

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout: int = tool_config.get("timeout", 60)
        self.parameter = tool_config.get("parameter", {})

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute INDRA DB API call based on operation type."""
        operation = arguments.get("operation", "")
        if not operation:
            operation = self.get_schema_const_operation()

        if operation == "get_statements":
            return self._get_statements(arguments)
        elif operation == "get_evidence_count":
            return self._get_evidence_count(arguments)
        elif operation == "get_statement_by_hash":
            return self._get_statement_by_hash(arguments)
        else:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}. Supported: get_statements, get_evidence_count, get_statement_by_hash",
            }

    def _get_statements(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get biological statements for an agent (gene/protein/chemical)."""
        agent = arguments.get("agent", "")
        if not agent:
            return {
                "status": "error",
                "error": "Parameter 'agent' is required (e.g., 'TP53', 'EGFR', 'gefitinib')",
            }
        params: Dict[str, Any] = {
            "agent": agent,
            "format": "json",
            "ev_limit": arguments.get("ev_limit", 2),
            "limit": arguments.get("limit", 10),
        }
        # INDRA pages its statements and the wrapper never asked for a page
        # past the first, so a caller had no way to reach the statements beyond
        # `limit` and was never told they existed.
        offset = arguments.get("offset")
        if offset:
            params["offset"] = offset
        stmt_type = arguments.get("type")
        if stmt_type:
            if stmt_type not in self.STATEMENT_TYPES:
                return {
                    "status": "error",
                    "error": f"Invalid type '{stmt_type}'. Valid types: {', '.join(self.STATEMENT_TYPES)}",
                }
            params["type"] = stmt_type

        agent2 = arguments.get("agent2")
        if agent2:
            params["agent1"] = agent2

        try:
            url = f"{INDRA_DB_URL}/statements/from_agents"
            resp = requests.get(url, params=params, timeout=self.timeout)
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"HTTP {resp.status_code} from INDRA DB",
                }
            data = resp.json()
            statements = data.get("statements", {})
            # INDRA returns the true per-statement evidence count, the aggregated
            # belief score and the source (reader/database) breakdown alongside
            # the statements, each keyed by the same hash. Without them a
            # statement backed by tens of thousands of evidences (TP53's top
            # Phosphorylation: 25,846) is reported only with `evidence_shown`
            # (<= ev_limit, default 2) and nothing says how many were cut, nor
            # how confident INDRA is in the claim, nor which readers support it.
            evidence_counts = data.get("evidence_counts", {})
            source_counts = data.get("source_counts", {})
            belief_scores = data.get("belief_scores", {})
            results: List[Dict[str, Any]] = []
            for hash_key, stmt in statements.items():
                entry: Dict[str, Any] = {
                    "hash": hash_key,
                    "type": stmt.get("type", ""),
                    # Aggregated confidence that the statement is correct given
                    # all its evidence -- the single most important field for
                    # weighing a literature-mined claim.
                    "belief": stmt.get("belief", belief_scores.get(hash_key)),
                }
                if stmt.get("subj"):
                    entry["subject"] = stmt["subj"].get("name", "")
                if stmt.get("obj"):
                    entry["object"] = stmt["obj"].get("name", "")
                if stmt.get("members"):
                    entry["members"] = [m.get("name", "") for m in stmt["members"] if m]
                evidence_list = stmt.get("evidence", [])
                entry["evidence_shown"] = len(evidence_list)
                # The true number of evidences supporting this statement, not
                # just the <= ev_limit returned. This is the undisclosed cap.
                entry["evidence_total"] = evidence_counts.get(hash_key)
                # Which readers/databases support it (zero-count sources removed).
                stmt_sources = source_counts.get(hash_key) or {}
                entry["source_counts"] = {src: n for src, n in stmt_sources.items() if n}
                entry["evidence"] = []
                for ev in evidence_list:
                    ev_text = ev.get("text", "") or ""
                    entry["evidence"].append(
                        {
                            "pmid": ev.get("pmid"),
                            "source": ev.get("source_api", ""),
                            "text": ev_text[:300],
                            "text_truncated": len(ev_text) > 300,
                        }
                    )
                results.append(entry)
            # INDRA sets next_offset to offset+limit while a full page comes
            # back and to null once the agent's statements run out, so it is
            # the only reliable "there is more" signal. The response's own
            # `end_of_statements` is not read on purpose: measured
            # 2026-12-28 it is True on every page of TP53, including pages
            # followed by more statements, so it cannot be believed.
            next_offset = data.get("next_offset")
            more_available = next_offset is not None
            page: Dict[str, Any] = {
                "agent": agent,
                "type_filter": stmt_type,
                "statements": results,
                "statements_returned": data.get("statements_returned", 0),
                "total_evidence": data.get("total_evidence", 0),
                "offset": offset or 0,
                "next_offset": next_offset,
                "more_available": more_available,
            }
            if more_available:
                page["note"] = (
                    "More statements match this query than were returned. Call "
                    f"again with offset={next_offset} (same agent, type and "
                    "limit) for the next page; each page holds different "
                    "statements. INDRA caps limit at 500 per call."
                )
            return {"status": "success", "data": page}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _get_evidence_count(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get total evidence count for an agent without fetching full statements."""
        agent = arguments.get("agent", "")
        if not agent:
            return {
                "status": "error",
                "error": "Parameter 'agent' is required",
            }
        try:
            # INDRA's `total_evidence` is the sum of evidence over the
            # statements a request returned, NOT an agent-wide total. At the
            # old limit=1 it was a single statement's count (TP53 -> 25,846)
            # returned as "total evidence for TP53", whose real total runs into
            # the hundreds of thousands. Summing every statement would need many
            # pages and times out for popular genes, so instead probe with a
            # cheap limit (fast even for TP53, ~6s) and disclose whether the sum
            # is the agent's exact total: when fewer than the limit come back,
            # the agent has only that many statements and the sum is exact.
            probe_limit = 2
            params: Dict[str, Any] = {
                "agent": agent,
                "format": "json",
                "ev_limit": 0,
                "limit": probe_limit,
            }
            stmt_type = arguments.get("type")
            if stmt_type:
                params["type"] = stmt_type
            url = f"{INDRA_DB_URL}/statements/from_agents"
            resp = requests.get(url, params=params, timeout=self.timeout)
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"HTTP {resp.status_code} from INDRA DB",
                }
            data = resp.json()
            statements_returned = data.get("statements_returned", 0)
            covers_all = statements_returned < probe_limit
            result: Dict[str, Any] = {
                "agent": agent,
                "type_filter": stmt_type,
                "total_evidence": data.get("total_evidence", 0),
                "statements_returned": statements_returned,
                # How many statements the total_evidence sum actually covers.
                "statements_counted": statements_returned,
                # True only when the sum spans every statement for the agent.
                "covers_all_statements": covers_all,
            }
            if not covers_all:
                result["note"] = (
                    "total_evidence is the sum over the "
                    f"{statements_returned} most-supported statements examined, "
                    "not the agent's grand total; the agent has more statements. "
                    "Use INDRA_get_statements (evidence_total per statement) to "
                    "enumerate them."
                )
            return {"status": "success", "data": result}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _get_statement_by_hash(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a specific statement by its hash with full evidence."""
        stmt_hash = arguments.get("hash", "")
        if not stmt_hash:
            return {
                "status": "error",
                "error": "Parameter 'hash' is required (statement hash from get_statements results)",
            }
        try:
            ev_limit = arguments.get("ev_limit", 10)
            url = f"{INDRA_DB_URL}/statements/from_hash/{stmt_hash}"
            resp = requests.get(
                url,
                params={"format": "json", "ev_limit": ev_limit},
                timeout=self.timeout,
            )
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"HTTP {resp.status_code}: Statement hash {stmt_hash} not found",
                }
            data = resp.json()
            statements = data.get("statements", {})
            if not statements:
                return {
                    "status": "error",
                    "error": f"No statement found for hash {stmt_hash}",
                }
            stmt = list(statements.values())[0]
            source_counts = data.get("source_counts", {}).get(stmt_hash) or {}
            result: Dict[str, Any] = {
                "hash": stmt_hash,
                "type": stmt.get("type", ""),
                # Aggregated confidence that the statement is correct given all
                # its evidence -- the central field for weighing the claim.
                "belief": stmt.get("belief"),
                "total_evidence": data.get("total_evidence", 0),
                # Which readers/databases support the statement (zero removed).
                "source_counts": {src: n for src, n in source_counts.items() if n},
            }
            if stmt.get("subj"):
                result["subject"] = stmt["subj"]
            if stmt.get("obj"):
                result["object"] = stmt["obj"]
            if stmt.get("members"):
                result["members"] = stmt["members"]
            evidence_list = stmt.get("evidence", [])
            result["evidence"] = []
            for ev in evidence_list:
                result["evidence"].append(
                    {
                        "pmid": ev.get("pmid"),
                        "source": ev.get("source_api", ""),
                        "text": ev.get("text", ""),
                        "annotations": ev.get("annotations", {}),
                        # Full publication references (DOI, PMCID, etc.) so an
                        # evidence item without a PMID can still be cited.
                        "text_refs": ev.get("text_refs", {}),
                    }
                )
            return {"status": "success", "data": result}
        except Exception as e:
            return {"status": "error", "error": str(e)}
