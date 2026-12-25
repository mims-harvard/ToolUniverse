"""
PDBePISA - Protein Interfaces, Surfaces, and Assemblies Tool

Provides access to PDBePISA (Proteins, Interfaces, Structures and Assemblies)
for analysing protein crystal structures to determine biological assemblies,
protein-protein interfaces, and per-chain interface participation.

The legacy PISA CGI/XML backend was retired in 2026 and those URLs now serve
the HTML single-page app rather than XML. The service moved to a FastAPI/JSON
backend at ``/pdbe/pdbe-kb/pisa/api/`` (the base URL the PISA front-end bundle
itself calls). That backend has no populated lookup-by-PDB-id archive (the
``/entry/`` routes return ``null`` for every id), so analysis is driven by
submitting a coordinate file: fetch the mmCIF for the PDB id from PDBe, POST it
to ``/submit``, poll ``/job-status`` until the job finishes, then read the JSON
results. Jobs are content-hash cached server-side, so repeated requests for the
same structure return quickly.

API base: https://www.ebi.ac.uk/pdbe/pdbe-kb/pisa/api/
Coordinates: https://files.rcsb.org/download/<id>.cif (PDBe as fallback)
Returns JSON. No authentication required.

Reference: Krissinel & Henrick, J Mol Biol 2007 (PMID: 17681537)
"""

import re
import time
import requests
from typing import Any, Dict, Optional
from .base_tool import BaseTool
from .tool_registry import register_tool


PISA_API_BASE = "https://www.ebi.ac.uk/pdbe/pdbe-kb/pisa/api"
# Both archives serve the same bytes, so PISA finds a job it has already run
# whichever is used. RCSB sends 4hhb in 2 s where PDBe took over 50 s.
PISA_COORD_URLS = (
    "https://files.rcsb.org/download/{pdb_id}.cif",
    "https://www.ebi.ac.uk/pdbe/entry-files/download/{pdb_id}.cif",
)


def _safe_float(value: Any) -> Optional[float]:
    """Coerce a value to float, returning None on failure."""
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _safe_int(value: Any) -> Optional[int]:
    """Coerce a value to int, returning None on failure."""
    if value is None:
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _is_symmetry_copy(row: Dict[str, Any]) -> Optional[bool]:
    """Whether the second side is a crystal-symmetry copy of the deposited one.

    PISA's own `crystallographic_contact` flag means something else: it stayed
    false for the A-B contact of 4hhb across X,Y,Z-1.
    """
    operation = row.get("symmetry_operation")
    if not operation:
        return None
    return re.sub(r"\s", "", operation).upper() != "X,Y,Z"


@register_tool("PDBePISATool")
class PDBePISATool(BaseTool):
    """
    Tool for querying PDBePISA (Protein Interfaces, Surfaces and Assemblies).

    PISA analyses crystal structures to identify biological assemblies,
    protein-protein interfaces, and surface properties.

    Supported operations:
    - get_interfaces: Get interface analysis for a PDB entry
    - get_assemblies: Get predicted biological assemblies (complexes)
    - get_monomer_analysis: Get per-chain interface participation
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.session = requests.Session()
        self.timeout = 30
        # PISA jobs are computed asynchronously; poll up to this many seconds.
        self.poll_budget = 90

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the PDBePISA API tool with given arguments."""
        # Feature-68B-006: operation is an internal config value, not a user
        # parameter. Fall back to arguments for backward compatibility.
        operation = self.tool_config.get("fields", {}).get(
            "operation", arguments.get("operation")
        )
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}

        operation_handlers = {
            "get_interfaces": self._get_interfaces,
            "get_assemblies": self._get_assemblies,
            "get_monomer_analysis": self._get_monomer_analysis,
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
            return {"status": "error", "error": "PDBePISA API request timed out"}
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to PDBePISA API"}
        except Exception as e:
            return {"status": "error", "error": f"PDBePISA operation failed: {str(e)}"}

    def _run_job(self, pdb_id: str) -> Dict[str, Any]:
        """
        Fetch the coordinate file for a PDB id, submit it to PISA, and poll
        until the analysis finishes.

        Returns ``{"ok": True, "job_id": ...}`` or
        ``{"ok": False, "error": ...}``.
        """
        pdb_id = pdb_id.strip().lower()
        if not pdb_id or not pdb_id.isalnum():
            return {
                "ok": False,
                "error": f"Invalid PDB id '{pdb_id}': expected an alphanumeric code (e.g. '4hhb').",
            }

        # 1. Fetch the deposited coordinates.
        coord, failure = None, ""
        for template in PISA_COORD_URLS:
            try:
                coord = self.session.get(
                    template.format(pdb_id=pdb_id), timeout=self.timeout
                )
            except requests.exceptions.RequestException as e:
                failure = str(e)
                continue
            if coord.status_code == 200:
                break
            failure = f"HTTP {coord.status_code}"
        if coord is None or coord.status_code != 200:
            if coord is not None and coord.status_code == 404:
                return {
                    "ok": False,
                    "error": f"PDB entry '{pdb_id}' not found (coordinate download returned HTTP 404).",
                }
            return {
                "ok": False,
                "error": f"Could not fetch coordinates for '{pdb_id}' ({failure}).",
            }

        # 2. Submit to PISA. 200/202 = accepted, 208 = already computed (cached).
        submit = self.session.post(
            f"{PISA_API_BASE}/submit",
            files={"file": (f"{pdb_id}.cif", coord.content, "chemical/x-cif")},
            timeout=self.timeout,
        )
        if submit.status_code not in (200, 202, 208):
            return {
                "ok": False,
                "error": f"PISA job submission failed (HTTP {submit.status_code}): {submit.text[:200]}",
            }
        job_id = submit.json().get("job_id")
        if not job_id:
            return {"ok": False, "error": "PISA submission did not return a job id."}

        # 3. Poll job-status: HTTP 202 = still running, 200 + status_code 0 = done,
        #    any non-zero status_code = failure.
        deadline = time.time() + self.poll_budget
        # Small entries finish within seconds, so start short.
        wait = 1.0
        while time.time() < deadline:
            status = self.session.get(
                f"{PISA_API_BASE}/job-status/{job_id}", timeout=self.timeout
            )
            if status.status_code == 202:
                time.sleep(wait)
                wait = min(wait * 1.5, 5.0)
                continue
            if status.status_code == 200:
                body = status.json()
                if body.get("status_code") == 0:
                    return {"ok": True, "job_id": job_id}
                return {
                    "ok": False,
                    "error": f"PISA analysis failed: {body.get('message', 'unknown error')}",
                }
            return {
                "ok": False,
                "error": f"PISA job-status returned HTTP {status.status_code}.",
            }

        return {
            "ok": False,
            "error": (
                f"PISA analysis for '{pdb_id}' did not finish within {self.poll_budget}s; "
                f"it is still being computed server-side (job {job_id}) - retry shortly."
            ),
        }

    def _get_json(self, path: str) -> Any:
        """GET a PISA results endpoint and return the parsed JSON body."""
        resp = self.session.get(f"{PISA_API_BASE}/{path}", timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def _interface_rows(self, job_id: str) -> list:
        """The interface table, each row completed with what its sides are.

        The table names both sides by chain only, so the haem of chain A against
        chain A reads as an "A-A" interface. The ancillary table says which side
        is a ligand and which symmetry operation the second side has.
        """
        rows = self._get_json(f"tabular-results/interfaces/{job_id}") or []
        extra = self._get_json(f"results/ancillary/interfaces/{job_id}")
        details = {
            d.get("interface_id"): d
            for d in (extra.get("interfaces") if isinstance(extra, dict) else None)
            or []
        }
        # Without this a ligand would read as the chain it sits in.
        if any(row.get("interface_id") not in details for row in rows):
            raise ValueError(
                "PISA did not say which sides of the interfaces are ligands; try again."
            )
        return [{**details[row.get("interface_id")], **row} for row in rows]

    @staticmethod
    def _side(row: Dict[str, Any], n: int) -> Dict[str, Any]:
        side = {
            "chain_id": (row.get(f"auth_asym_id_{n}") or "").strip(),
            "ligand": row.get(f"ccd_id_{n}"),
        }
        if side["ligand"]:
            side["ligand_residue"] = _safe_int(row.get(f"auth_seq_id_start_{n}"))
        return side

    def _get_interfaces(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get interface analysis for a PDB entry."""
        pdb_id = arguments.get("pdb_id")
        if not pdb_id:
            return {"status": "error", "error": "pdb_id parameter is required"}

        job = self._run_job(pdb_id)
        if not job["ok"]:
            return {"status": "error", "error": job["error"]}

        rows = self._interface_rows(job["job_id"])
        interfaces = []
        for row in rows:
            interfaces.append(
                {
                    "id": _safe_int(row.get("interface_id")),
                    "type": _safe_int(row.get("int_type")),
                    "interface_area": _safe_float(row.get("int_area")),
                    "solvation_energy": _safe_float(row.get("int_solv_energy")),
                    "p_value": _safe_float(row.get("pvalue")),
                    "css_score": _safe_float(row.get("css")),
                    "n_h_bonds": _safe_int(row.get("n_h_bonds")),
                    "n_salt_bridges": _safe_int(row.get("n_salt_bridges")),
                    "n_ss_bonds": _safe_int(row.get("n_ss_bonds")),
                    "complex_keys_with_interface": row.get(
                        "complex_keys_with_interface"
                    )
                    or [],
                    "symmetry_copy": _is_symmetry_copy(row),
                    "symmetry_operation": row.get("symmetry_operation"),
                    "covalent": row.get("contains_covalent_linkage"),
                    "molecules": [
                        {
                            **self._side(row, n),
                            "interface_residues": _safe_int(row.get(f"int_nres_{n}")),
                            "interface_atoms": _safe_int(row.get(f"int_natoms_{n}")),
                        }
                        for n in (1, 2)
                    ],
                }
            )

        return {
            "status": "success",
            "data": {
                "pdb_code": pdb_id.strip().lower(),
                "n_interfaces": len(interfaces),
                "interfaces": interfaces,
            },
        }

    def _get_assemblies(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get predicted biological assemblies (complexes) for a PDB entry."""
        pdb_id = arguments.get("pdb_id")
        if not pdb_id:
            return {"status": "error", "error": "pdb_id parameter is required"}

        job = self._run_job(pdb_id)
        if not job["ok"]:
            return {"status": "error", "error": job["error"]}

        rows = self._get_json(f"tabular-results/complexes/{job['job_id']}") or []
        assemblies = []
        for row in rows:
            assemblies.append(
                {
                    "id": _safe_int(row.get("complex_key")),
                    # Complexes with the same set id fill the crystal together;
                    # different ids are alternative solutions.
                    "pqs_set_id": _safe_int(row.get("pqs_set_id")),
                    "analysis_type": (row.get("pisa_analysis_type") or "").strip(),
                    "formula": (row.get("formula") or "").strip(),
                    "composition": (row.get("composition") or "").strip(),
                    "macromolecular_size": _safe_int(row.get("mmsize")),
                    "dissociation_energy": _safe_float(row.get("diss_energy")),
                    "interaction_energy": _safe_float(row.get("int_energy")),
                    "accessible_surface_area": _safe_float(row.get("asa")),
                    "buried_surface_area": _safe_float(row.get("bsa")),
                    "entropy": _safe_float(row.get("entropy")),
                    "n_unit_cells": _safe_int(row.get("n_uc")),
                    "symmetry_number": _safe_int(row.get("symmetry_number")),
                    "n_interfaces": _safe_int(row.get("n_interfaces")),
                }
            )

        return {
            "status": "success",
            "data": {
                "pdb_code": pdb_id.strip().lower(),
                "total_assemblies": len(assemblies),
                "assemblies": assemblies,
            },
        }

    def _get_monomer_analysis(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get per-chain interface participation.

        Aggregates the interface table by chain: for each interface both
        participating chains contribute one participation record, giving the
        total buried area and the interfaces each chain takes part in.
        """
        pdb_id = arguments.get("pdb_id")
        if not pdb_id:
            return {"status": "error", "error": "pdb_id parameter is required"}

        job = self._run_job(pdb_id)
        if not job["ok"]:
            return {"status": "error", "error": job["error"]}

        rows = self._interface_rows(job["job_id"])
        chain_data: Dict[str, Any] = {}
        ligands: Dict[str, Any] = {}
        for row in rows:
            iface_id = _safe_int(row.get("interface_id"))
            area = _safe_float(row.get("int_area"))
            solv = _safe_float(row.get("int_solv_energy"))
            for n in (1, 2):
                side = self._side(row, n)
                chain_id, nres = side["chain_id"], row.get(f"int_nres_{n}")
                if side["ligand"]:
                    # A ligand carries its chain's letter but is not the chain.
                    key = f"[{side['ligand']}]{chain_id}:{side['ligand_residue']}"
                    group, head = ligands, {"component_id": key, **side}
                else:
                    key, group, head = chain_id, chain_data, {"chain_id": chain_id}
                cd = group.setdefault(
                    key,
                    {
                        **head,
                        "total_interface_area": 0.0,
                        "symmetry_copy_area": 0.0,
                        "interface_count": 0,
                        "interface_participations": [],
                    },
                )
                if area is not None:
                    cd["total_interface_area"] += area
                    if _is_symmetry_copy(row):
                        cd["symmetry_copy_area"] += area
                cd["interface_count"] += 1
                cd["interface_participations"].append(
                    {
                        "interface_id": iface_id,
                        "interface_area": area,
                        "solvation_energy": solv,
                        "interface_residues": _safe_int(nres),
                    }
                )

        return {
            "status": "success",
            "data": {
                "pdb_code": pdb_id.strip().lower(),
                "n_interfaces": len(rows),
                "chains": list(chain_data.values()),
                "ligands": list(ligands.values()),
            },
        }
