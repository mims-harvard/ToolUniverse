"""
PED (Protein Ensemble Database) Tool

Access to PED, the Protein Ensemble Database (https://proteinensemble.org),
the primary community resource for deposited structural ensembles of
intrinsically disordered proteins (IDPs) and flexible/multi-conformational
regions. Each PED entry collects one or more conformational *ensembles*
(sets of models) together with the construct sequence, UniProt mapping,
post-translational modifications, the experimental data and the ensemble
calculation method used to generate it, plus publication and ontology
cross-references.

PED is distinct from single-structure resources already in ToolUniverse:
RCSB/PDBe hold one experimental structure per entry, AlphaFold DB holds a
single predicted model per protein, and MDDB holds molecular-dynamics
trajectories. PED holds *curated multi-state ensembles* for disordered /
flexible proteins. It complements the disorder-annotation tools (DisProt,
MobiDB, IUPred3), which describe *where* disorder is but not its ensemble.

Backend: the open PED deposition REST API at
https://deposition.proteinensemble.org/v1 (no authentication required).

Reference: Ghafouri et al., "PED in 2024: improving the community deposition
of structural ensembles for intrinsically disordered proteins", Nucleic Acids
Research 2024 (PMID: 37904608).
"""

from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

PED_BASE = "https://deposition.proteinensemble.org/v1"
_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


@register_tool("PEDTool")
class PEDTool(BaseTool):
    """Query the Protein Ensemble Database through its public REST API.

    One class serves three operations, each registered as its own wrapper and
    selected through ``fields.operation`` in the tool config:
      - ``search_entries`` : browse entries, optionally filtered by UniProt acc
      - ``get_entry``      : full entry metadata (ensembles summarised)
      - ``get_ensemble``   : one ensemble's chains/sequence + coordinate URL
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "search_entries"
        )

    def _get(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """GET a PED endpoint, returning the parsed JSON under ``_ok`` on
        success or an error envelope (never raising)."""
        try:
            resp = requests.get(
                f"{PED_BASE}{path}",
                params=params,
                headers={"User-Agent": _UA, "Accept": "application/json"},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            return {"_ok": resp.json()}
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.HTTPError as err:
            code = err.response.status_code if err.response is not None else "unknown"
            if code == 404:
                return {"status": "error", "error": "Not found in PED"}
            return {"status": "error", "error": f"HTTP {code} from PED"}
        except ValueError:
            return {"status": "error", "error": "PED returned a non-JSON response"}
        except requests.exceptions.RequestException as err:
            return {"status": "error", "error": f"Request failed: {err}"}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = self.operation
        if operation == "search_entries":
            return self._search_entries(arguments)
        if operation == "get_entry":
            return self._get_entry(arguments)
        if operation == "get_ensemble":
            return self._get_ensemble(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    @staticmethod
    def _ensemble_pdb_url(ped_id: str, ensemble_id: str) -> str:
        return f"{PED_BASE}/entries/{ped_id}/ensembles/{ensemble_id}/ensemble-pdb"

    @staticmethod
    def _uniprot_accessions(construct_chains: Any) -> List[str]:
        """The distinct UniProt accessions a search row maps to.

        The search endpoint carries them under ``construct_chains[].fragments[].
        uniprot_acc`` -- the join key the caller filtered on. The old row
        dropped them, so a browse filtered by UniProt returned entries that
        never named the protein they were matched on.
        """
        accs: List[str] = []
        for ch in construct_chains or []:
            if not isinstance(ch, dict):
                continue
            for frag in ch.get("fragments") or []:
                if not isinstance(frag, dict):
                    continue
                acc = frag.get("uniprot_acc")
                if acc and acc not in accs:
                    accs.append(acc)
        return accs

    @staticmethod
    def _cross_references(desc: Dict[str, Any]) -> List[Dict[str, Any]]:
        """External database links a search row carries (DisProt, BMRB, ...).

        The search endpoint returns ``entry_cross_reference`` and
        ``experimental_cross_reference``; both were dropped, so a browse of an
        ensemble database returned no link to the disorder/NMR records each
        entry is derived from.
        """
        refs: List[Dict[str, Any]] = []
        for key in ("entry_cross_reference", "experimental_cross_reference"):
            for ref in desc.get(key) or []:
                if isinstance(ref, dict) and (ref.get("db") or ref.get("id")):
                    refs.append({"db": ref.get("db"), "id": ref.get("id")})
        return refs

    @staticmethod
    def _chain_summary(chains: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Per-chain name/type/sequence, dropping the per-residue array."""
        out = []
        for ch in chains or []:
            if not isinstance(ch, dict):
                continue
            residues = ch.get("residues") or []
            out.append(
                {
                    "chain_name": ch.get("chain_name"),
                    "chain_type": ch.get("chain_type"),
                    "sequence": ch.get("sequence"),
                    "num_residues": len(residues),
                }
            )
        return out

    def _search_entries(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        uniprot_acc = arguments.get("uniprot_acc")
        limit = arguments.get("limit") or 20
        offset = arguments.get("offset") or 0
        try:
            limit = max(1, min(int(limit), 100))
            offset = max(0, int(offset))
        except (TypeError, ValueError):
            return {"status": "error", "error": "limit and offset must be integers"}

        params: Dict[str, Any] = {"limit": limit, "offset": offset}
        if uniprot_acc and str(uniprot_acc).strip():
            params["uniprot_acc"] = str(uniprot_acc).strip()

        result = self._get("/entries", params)
        if "status" in result:
            return result
        payload = result["_ok"]
        rows = []
        for r in payload.get("result", []) or []:
            desc = r.get("description", {}) or {}
            # The search endpoint's lighter record does NOT carry
            # ``publication_identifier`` (only the full get_entry record does),
            # so the old row reported it null on every result. Drop it and
            # surface what the search payload actually answers: the UniProt
            # join key, external cross-references, and the model count.
            rows.append(
                {
                    "entry_id": r.get("entry_id"),
                    "title": desc.get("title"),
                    "uniprot_accessions": self._uniprot_accessions(
                        r.get("construct_chains")
                    ),
                    "cross_references": self._cross_references(desc),
                    "num_models": r.get("models_count"),
                }
            )
        return {
            "status": "success",
            "uniprot_acc": params.get("uniprot_acc"),
            "count": payload.get("count"),
            "limit": payload.get("limit", limit),
            "offset": payload.get("offset", offset),
            "returned": len(rows),
            "data": rows,
        }

    def _get_entry(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        ped_id = arguments.get("ped_id")
        if not ped_id or not str(ped_id).strip():
            return {"status": "error", "error": "Missing required parameter: ped_id"}
        ped_id = str(ped_id).strip().upper()

        result = self._get(f"/entries/{ped_id}", {})
        if "status" in result:
            return result
        payload = result["_ok"]

        ensembles = []
        for e in payload.get("ensembles", []) or []:
            det = e.get("ensemble_details", {}) or {}
            ensembles.append(
                {
                    "ensemble_id": e.get("ensemble_id"),
                    "models": e.get("models"),
                    "only_CA": det.get("only_CA"),
                    "chains": self._chain_summary(det.get("chains", [])),
                    "ensemble_pdb_url": self._ensemble_pdb_url(
                        ped_id, e.get("ensemble_id")
                    ),
                }
            )

        data = {
            "entry_id": payload.get("entry_id"),
            "version": payload.get("version"),
            "creation_date": payload.get("creation_date"),
            "description": payload.get("description"),
            "construct_chains": payload.get("construct_chains"),
            "ensembles_type": payload.get("ensembles_type"),
            "num_ensembles": len(ensembles),
            "ensembles": ensembles,
        }
        return {"status": "success", "data": data}

    def _get_ensemble(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        ped_id = arguments.get("ped_id")
        ensemble_id = arguments.get("ensemble_id")
        if not ped_id or not str(ped_id).strip():
            return {"status": "error", "error": "Missing required parameter: ped_id"}
        if not ensemble_id or not str(ensemble_id).strip():
            return {
                "status": "error",
                "error": "Missing required parameter: ensemble_id",
            }
        ped_id = str(ped_id).strip().upper()
        ensemble_id = str(ensemble_id).strip()

        result = self._get(f"/entries/{ped_id}", {})
        if "status" in result:
            return result
        payload = result["_ok"]

        match = None
        for e in payload.get("ensembles", []) or []:
            if e.get("ensemble_id") == ensemble_id:
                match = e
                break
        if match is None:
            available = [
                e.get("ensemble_id") for e in payload.get("ensembles", []) or []
            ]
            return {
                "status": "error",
                "error": (
                    f"Ensemble '{ensemble_id}' not found in {ped_id}. "
                    f"Available: {', '.join(a for a in available if a)}"
                ),
            }

        det = match.get("ensemble_details", {}) or {}
        chains = []
        for ch in det.get("chains", []) or []:
            if not isinstance(ch, dict):
                continue
            chains.append(
                {
                    "chain_name": ch.get("chain_name"),
                    "chain_type": ch.get("chain_type"),
                    "sequence": ch.get("sequence"),
                    "residues": ch.get("residues"),
                }
            )
        data = {
            "entry_id": ped_id,
            "ensemble_id": ensemble_id,
            "models": match.get("models"),
            "only_CA": det.get("only_CA"),
            "chains": chains,
            "ensemble_pdb_url": self._ensemble_pdb_url(ped_id, ensemble_id),
        }
        return {"status": "success", "data": data}
