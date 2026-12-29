# rcsb_data_tool.py
"""
RCSB PDB Data API tool for ToolUniverse.

Provides access to the RCSB PDB Data API REST endpoints for retrieving
detailed structural metadata, assembly information, and non-polymer entity
(ligand/small molecule) data from PDB structures.

API: https://data.rcsb.org/
No authentication required. Free public access.
"""

import requests
from typing import Dict, Any, Optional
from .base_tool import BaseTool


RCSB_DATA_BASE_URL = "https://data.rcsb.org/rest/v1/core"


class RCSBDataTool(BaseTool):
    """
    Tool for RCSB PDB Data API providing direct REST access to PDB
    structure metadata, biological assembly info, and non-polymer entities.

    Complements existing RCSB GraphQL and Search tools by providing
    simpler, direct access to individual resource endpoints.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "entry")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the RCSB Data API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"RCSB Data API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to RCSB Data API"}
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            if code == 404:
                return {
                    "status": "error",
                    "error": f"Entry not found in RCSB PDB: {arguments}",
                }
            return {"status": "error", "error": f"RCSB Data API HTTP error: {code}"}
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying RCSB Data API: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint."""
        # Accept the RCSB-native term 'entry_id' (and plain 'id') as aliases for
        # 'pdb_id' — the REST endpoint is /core/entry/{id}, so users reach for it.
        if not arguments.get("pdb_id"):
            alias = arguments.get("entry_id") or arguments.get("id")
            if alias:
                arguments = {**arguments, "pdb_id": alias}
        if self.endpoint == "entry":
            return self._get_entry(arguments)
        elif self.endpoint == "assembly":
            return self._get_assembly(arguments)
        elif self.endpoint == "nonpolymer_entity":
            return self._get_nonpolymer_entity(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _get_entry(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get comprehensive entry details for a PDB structure."""
        pdb_id = arguments.get("pdb_id", "").upper()
        if not pdb_id:
            return {
                "status": "error",
                "error": "pdb_id parameter is required (e.g., '4HHB', '1TUP')",
            }

        url = f"{RCSB_DATA_BASE_URL}/entry/{pdb_id}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        entry_info = data.get("rcsb_entry_info", {})
        struct = data.get("struct", {})
        exptl = data.get("exptl", [])
        accession = data.get("rcsb_accession_info", {})
        cell = data.get("cell", {})
        symmetry = data.get("symmetry", {})

        # Extract experiment details
        experiments = []
        for exp in exptl:
            experiments.append(
                {
                    "method": exp.get("method"),
                    "crystals_number": exp.get("crystals_number"),
                }
            )

        # Extract resolution
        resolution = entry_info.get("resolution_combined", [])

        return {
            "status": "success",
            "data": {
                "pdb_id": data.get("rcsb_id"),
                "title": struct.get("title"),
                "method": experiments[0].get("method") if experiments else None,
                "resolution": resolution[0] if resolution else None,
                "deposit_date": accession.get("deposit_date"),
                "release_date": accession.get("initial_release_date"),
                "revision_date": accession.get("revision_date"),
                "polymer_entity_count": entry_info.get("polymer_entity_count"),
                "nonpolymer_entity_count": entry_info.get("nonpolymer_entity_count"),
                "deposited_atom_count": entry_info.get("deposited_atom_count"),
                # The number of deposited models (1 for X-ray, the ensemble
                # size for NMR). Previously this key was populated from
                # `deposited_modeled_polymer_monomer_count` -- the count of
                # modeled residues, an entirely different quantity -- so a
                # caller asking "how many models" got the monomer count
                # instead (4HHB reported 574; it has 1 model, 574 modeled
                # monomers). Read the correct field and surface the monomer
                # count under its own name.
                "deposited_model_count": entry_info.get("deposited_model_count"),
                "deposited_modeled_polymer_monomer_count": entry_info.get(
                    "deposited_modeled_polymer_monomer_count"
                ),
                # RCSB documents rcsb_entry_info.molecular_weight as "the
                # molecular mass (KDa) of polymer and non-polymer entities";
                # 4HHB answers 64.74, i.e. 64.74 kDa. Under the bare name
                # `molecular_weight` that reads as 64.74 Da -- a factor of a
                # thousand out, and inconsistent with this same wrapper's
                # chemical-component weights, which are in daltons. Name the
                # unit, as RCSBGraphQL_get_structure_summary already does.
                "molecular_weight_kda": entry_info.get("molecular_weight"),
                "assembly_count": entry_info.get("assembly_count"),
                "space_group": symmetry.get("space_group_name_H_M"),
                "unit_cell": {
                    "a": cell.get("length_a"),
                    "b": cell.get("length_b"),
                    "c": cell.get("length_c"),
                    "alpha": cell.get("angle_alpha"),
                    "beta": cell.get("angle_beta"),
                    "gamma": cell.get("angle_gamma"),
                }
                if cell
                else None,
            },
            "metadata": {
                "source": "RCSB PDB Data API",
                "pdb_id": pdb_id,
            },
        }

    def _get_assembly(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get biological assembly details for a PDB structure."""
        pdb_id = arguments.get("pdb_id", "").upper()
        assembly_id = arguments.get("assembly_id", "1")
        if not pdb_id:
            return {
                "status": "error",
                "error": "pdb_id parameter is required (e.g., '4HHB', '1TUP')",
            }

        operation_limit = min(max(1, int(arguments.get("operation_limit", 10))), 1000)
        operation_offset = max(0, int(arguments.get("operation_offset", 0)))
        evidence_limit = min(max(1, int(arguments.get("evidence_limit", 5))), 1000)
        evidence_offset = max(0, int(arguments.get("evidence_offset", 0)))

        url = f"{RCSB_DATA_BASE_URL}/assembly/{pdb_id}/{assembly_id}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        assembly_info = data.get("rcsb_assembly_info", {})
        struct_assembly = data.get("pdbx_struct_assembly", {})
        oper_list = data.get("pdbx_struct_oper_list", [])
        auth_evidence = data.get("pdbx_struct_assembly_auth_evidence", [])

        # Extract a caller-selectable operations window.
        operations = []
        operation_page = oper_list[
            operation_offset : operation_offset + operation_limit
        ]
        for op in operation_page:
            operations.append(
                {
                    "id": op.get("id"),
                    "type": op.get("type"),
                    "name": op.get("name"),
                }
            )

        # Extract a caller-selectable evidence window.
        evidence = []
        evidence_page = auth_evidence[
            evidence_offset : evidence_offset + evidence_limit
        ]
        for ev in evidence_page:
            evidence.append(
                {
                    "experimental_support": ev.get("experimental_support"),
                    "details": ev.get("details"),
                }
            )

        operation_has_more = operation_offset + len(operations) < len(oper_list)
        evidence_has_more = evidence_offset + len(evidence) < len(auth_evidence)

        return {
            "status": "success",
            "data": {
                "pdb_id": pdb_id,
                "assembly_id": data.get("rcsb_id"),
                "oligomeric_details": struct_assembly.get("oligomeric_details"),
                "oligomeric_count": struct_assembly.get("oligomeric_count"),
                "method_details": struct_assembly.get("method_details"),
                "polymer_entity_count": assembly_info.get("polymer_entity_count"),
                "nonpolymer_entity_count": assembly_info.get("nonpolymer_entity_count"),
                "polymer_entity_instance_count": assembly_info.get(
                    "polymer_entity_instance_count"
                ),
                "total_polymer_monomer_count": assembly_info.get(
                    "total_polymer_monomer_count"
                ),
                "operations": operations,
                "operation_count": len(oper_list),
                "operations_pagination": {
                    "offset": operation_offset,
                    "limit": operation_limit,
                    "returned": len(operations),
                    "has_more": operation_has_more,
                    "next_offset": (
                        operation_offset + len(operations)
                        if operation_has_more
                        else None
                    ),
                },
                "evidence": evidence,
                "evidence_count": len(auth_evidence),
                "evidence_pagination": {
                    "offset": evidence_offset,
                    "limit": evidence_limit,
                    "returned": len(evidence),
                    "has_more": evidence_has_more,
                    "next_offset": (
                        evidence_offset + len(evidence) if evidence_has_more else None
                    ),
                },
            },
            "metadata": {
                "source": "RCSB PDB Data API - Assembly",
                "pdb_id": pdb_id,
                "assembly_id": assembly_id,
            },
        }

    def _get_nonpolymer_entity(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get non-polymer entity (ligand/small molecule) details."""
        pdb_id = arguments.get("pdb_id", "").upper()
        entity_id = arguments.get("entity_id", "")
        if not pdb_id or not entity_id:
            return {
                "status": "error",
                "error": "Both pdb_id and entity_id are required (e.g., pdb_id='4HHB', entity_id='3')",
            }

        url = f"{RCSB_DATA_BASE_URL}/nonpolymer_entity/{pdb_id}/{entity_id}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        entity_nonpoly = data.get("pdbx_entity_nonpoly", {})
        nonpoly_info = data.get("rcsb_nonpolymer_entity", {})
        container_ids = data.get("rcsb_nonpolymer_entity_container_identifiers", {})
        drugbank = data.get("rcsb_nonpolymer_entity_annotation", [])

        # Extract annotations. The annotation list is capped, so report the
        # full count and whether it was truncated rather than cutting silently
        # ("any DrugBank or other database annotations" in the description must
        # not quietly become "the first 10").
        annotation_limit = 10
        annotations = []
        for ann in drugbank[:annotation_limit]:
            annotations.append(
                {
                    "type": ann.get("type"),
                    "annotation_id": ann.get("annotation_id"),
                    "name": ann.get("name"),
                    "description": ann.get("description"),
                }
            )

        return {
            "status": "success",
            "data": {
                "pdb_id": pdb_id,
                "entity_id": data.get("rcsb_id"),
                "name": entity_nonpoly.get("name"),
                "comp_id": entity_nonpoly.get("comp_id"),
                # RCSB documents rcsb_nonpolymer_entity.formula_weight as
                # "Formula mass (KDa) of the entity": heme comes back as
                # 0.616, not the 616.49 daltons every other ligand source
                # (including this wrapper's own chem-comp tools) reports.
                # Name the unit and also give daltons, so a ligand weight can
                # be compared with one from anywhere else. RCSB rounds the kDa
                # figure to three decimals, so the dalton value is good to
                # about 1 Da (616.0 against the component's own 616.49).
                "formula_weight_kda": nonpoly_info.get("formula_weight"),
                "formula_weight_da": (
                    round(nonpoly_info["formula_weight"] * 1000, 3)
                    if isinstance(nonpoly_info.get("formula_weight"), (int, float))
                    else None
                ),
                # How many copies of this ligand/cofactor/ion are bound in the
                # structure (4 heme groups in 4HHB, one per globin chain) --
                # part of "what ligands are bound" and previously dropped.
                "number_of_molecules": nonpoly_info.get("pdbx_number_of_molecules"),
                "details": nonpoly_info.get("details"),
                "auth_asym_ids": container_ids.get("auth_asym_ids", []),
                "annotations": annotations,
                "annotation_count": len(drugbank),
                "annotations_truncated": len(drugbank) > annotation_limit,
            },
            "metadata": {
                "source": "RCSB PDB Data API - Nonpolymer Entity",
                "pdb_id": pdb_id,
                "entity_id": entity_id,
            },
        }
