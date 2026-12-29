# rcsb_graphql_tool.py
"""
RCSB PDB GraphQL Data API tool for ToolUniverse.

The RCSB PDB Data API (GraphQL) provides rich, structured access to
PDB structure details, ligand/chemical component information, and
polymer entity data. Supports batch queries for multiple entries.

API: https://data.rcsb.org/graphql
No authentication required. Free public access.
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool

RCSB_GRAPHQL_URL = "https://data.rcsb.org/graphql"


@register_tool("RCSBGraphQLTool")
class RCSBGraphQLTool(BaseTool):
    """
    Tool for querying the RCSB PDB Data API via GraphQL.

    Supports:
    - Structure summary (title, resolution, method, citation, etc.)
    - Chemical component / ligand details (formula, SMILES, targets)
    - Polymer entity details (sequence, annotations, descriptions)

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "structure_summary")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the RCSB GraphQL query."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"RCSB Data API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to RCSB Data API"}
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying RCSB Data API: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate GraphQL query."""
        if self.endpoint == "structure_summary":
            return self._get_structure_summary(arguments)
        elif self.endpoint == "ligand_info":
            return self._get_ligand_info(arguments)
        elif self.endpoint == "polymer_entity":
            return self._get_polymer_entity(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _execute_graphql(self, query_str: str) -> Dict[str, Any]:
        """Execute a GraphQL query against the RCSB Data API."""
        response = requests.post(
            RCSB_GRAPHQL_URL,
            json={"query": query_str},
            headers={"Content-Type": "application/json"},
            timeout=self.timeout,
        )
        response.raise_for_status()
        result = response.json()

        if "errors" in result:
            error_msgs = [e.get("message", "") for e in result["errors"]]
            return {
                "status": "error",
                "error": f"GraphQL errors: {'; '.join(error_msgs)}",
            }

        return result

    def _get_structure_summary(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get comprehensive structure summary for one or more PDB IDs."""
        pdb_ids = arguments.get("pdb_ids")
        pdb_id = arguments.get("pdb_id")

        if pdb_id and not pdb_ids:
            pdb_ids = [pdb_id]
        elif isinstance(pdb_ids, str):
            pdb_ids = [p.strip() for p in pdb_ids.split(",")]

        if not pdb_ids:
            return {
                "status": "error",
                "error": "pdb_id or pdb_ids parameter is required (e.g., '4HHB' or '4HHB,1TUP')",
            }

        # Uppercase PDB IDs
        pdb_ids = [p.upper().strip() for p in pdb_ids]

        ids_str = '", "'.join(pdb_ids)
        query_str = f'''{{
            entries(entry_ids: ["{ids_str}"]) {{
                rcsb_id
                struct {{
                    title
                }}
                rcsb_entry_info {{
                    resolution_combined
                    molecular_weight
                    deposited_atom_count
                    polymer_entity_count
                    nonpolymer_entity_count
                    experimental_method
                }}
                rcsb_accession_info {{
                    deposit_date
                    initial_release_date
                }}
                rcsb_primary_citation {{
                    pdbx_database_id_PubMed
                    title
                    journal_abbrev
                    year
                }}
                exptl {{
                    method
                }}
                cell {{
                    length_a
                    length_b
                    length_c
                }}
            }}
        }}'''

        result = self._execute_graphql(query_str)
        if "error" in result:
            return result

        entries = result.get("data", {}).get("entries", [])
        if not entries:
            return {
                "status": "success",
                "data": [],
                "metadata": {
                    "source": "RCSB PDB GraphQL Data API",
                    "requested_ids": pdb_ids,
                    "returned": 0,
                },
            }

        structures = []
        for entry in entries:
            if entry is None:
                continue
            info = entry.get("rcsb_entry_info") or {}
            accession = entry.get("rcsb_accession_info") or {}
            citation = entry.get("rcsb_primary_citation") or {}
            struct = entry.get("struct") or {}
            cell = entry.get("cell") or {}

            resolution = info.get("resolution_combined")
            if isinstance(resolution, list) and resolution:
                resolution = resolution[0]

            structures.append(
                {
                    "pdb_id": entry.get("rcsb_id"),
                    "title": struct.get("title"),
                    "resolution": resolution,
                    "molecular_weight_kda": info.get("molecular_weight"),
                    "atom_count": info.get("deposited_atom_count"),
                    "polymer_entity_count": info.get("polymer_entity_count"),
                    "nonpolymer_entity_count": info.get("nonpolymer_entity_count"),
                    "experimental_method": info.get("experimental_method"),
                    "deposit_date": accession.get("deposit_date"),
                    "release_date": accession.get("initial_release_date"),
                    "citation_pubmed_id": citation.get("pdbx_database_id_PubMed"),
                    "citation_title": citation.get("title"),
                    "citation_journal": citation.get("journal_abbrev"),
                    "citation_year": citation.get("year"),
                    "unit_cell_a": cell.get("length_a"),
                    "unit_cell_b": cell.get("length_b"),
                    "unit_cell_c": cell.get("length_c"),
                }
            )

        return {
            "status": "success",
            "data": structures,
            "metadata": {
                "source": "RCSB PDB GraphQL Data API",
                "requested_ids": pdb_ids,
                "returned": len(structures),
            },
        }

    def _get_ligand_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get chemical component (ligand) information from PDB."""
        comp_id = arguments.get("comp_id", "")
        if not comp_id:
            return {
                "status": "error",
                "error": "comp_id parameter is required (e.g., 'ATP', 'HEM', 'NAG')",
            }

        comp_id = comp_id.upper().strip()

        query_str = f'''{{
            chem_comp(comp_id: "{comp_id}") {{
                chem_comp {{
                    id
                    name
                    formula
                    formula_weight
                    type
                    mon_nstd_parent_comp_id
                }}
                rcsb_chem_comp_descriptor {{
                    InChIKey
                    SMILES
                }}
                rcsb_chem_comp_info {{
                    initial_release_date
                }}
                rcsb_chem_comp_target {{
                    target_actions
                    comp_id
                    name
                    provenance_source
                    reference_database_accession_code
                    reference_database_name
                }}
            }}
        }}'''

        result = self._execute_graphql(query_str)
        if "error" in result:
            return result

        comp = result.get("data", {}).get("chem_comp")
        if not comp:
            return {
                "status": "error",
                "error": f"Chemical component '{comp_id}' not found in PDB",
            }

        basic = comp.get("chem_comp") or {}
        descriptor = comp.get("rcsb_chem_comp_descriptor") or {}
        info = comp.get("rcsb_chem_comp_info") or {}
        targets_raw = comp.get("rcsb_chem_comp_target") or []

        targets = []
        for t in targets_raw:
            targets.append(
                {
                    "name": t.get("name"),
                    "actions": t.get("target_actions"),
                    "provenance": t.get("provenance_source"),
                    "accession": t.get("reference_database_accession_code"),
                    "database": t.get("reference_database_name"),
                }
            )

        return {
            "status": "success",
            "data": {
                "comp_id": basic.get("id"),
                "name": basic.get("name"),
                "formula": basic.get("formula"),
                "formula_weight": basic.get("formula_weight"),
                "type": basic.get("type"),
                "parent_comp_id": basic.get("mon_nstd_parent_comp_id"),
                "inchikey": descriptor.get("InChIKey"),
                "smiles": descriptor.get("SMILES"),
                "initial_release_date": info.get("initial_release_date"),
                "targets": targets,
            },
            "metadata": {
                "source": "RCSB PDB GraphQL Data API",
                "comp_id": comp_id,
                "target_count": len(targets),
            },
        }

    #: The per-entity selection, shared by the whole-entry and the
    #: explicit-entity queries so both return identical records.
    _ENTITY_SELECTION = """
                rcsb_id
                rcsb_polymer_entity {
                    pdbx_description
                }
                entity_poly {
                    pdbx_strand_id
                    rcsb_entity_polymer_type
                    type
                    pdbx_seq_one_letter_code_can
                }
                rcsb_polymer_entity_annotation {
                    annotation_id
                    type
                    name
                    description
                    provenance_source
                }
                rcsb_entity_source_organism {
                    scientific_name
                    ncbi_taxonomy_id
                }
    """

    @staticmethod
    def _polymer_record(entity: Dict[str, Any]) -> Dict[str, Any]:
        """One polymer entity, flattened."""
        desc_obj = entity.get("rcsb_polymer_entity") or {}
        poly = entity.get("entity_poly") or {}
        annotations_raw = entity.get("rcsb_polymer_entity_annotation") or []
        organisms_raw = entity.get("rcsb_entity_source_organism") or []

        # `name` is what makes an annotation readable -- "hemoglobin complex"
        # for GO:0005833, "Globin (Globin)" for PF00042. RCSB leaves
        # `description` null on these records (all 27 of 4HHB_1's GO/Pfam/
        # InterPro annotations carry a name and none carries a description),
        # so asking only for `description` returned a list of bare accessions
        # under a tool that promises annotations and descriptions.
        annotations = [
            {
                "id": a.get("annotation_id"),
                "type": a.get("type"),
                "name": a.get("name"),
                "description": a.get("description"),
                "provenance_source": a.get("provenance_source"),
            }
            for a in annotations_raw
        ]
        organisms = [
            {
                "scientific_name": o.get("scientific_name"),
                "ncbi_taxonomy_id": o.get("ncbi_taxonomy_id"),
            }
            for o in organisms_raw
        ]
        sequence = poly.get("pdbx_seq_one_letter_code_can", "")

        return {
            "entity_id": entity.get("rcsb_id"),
            "description": desc_obj.get("pdbx_description"),
            "chain_ids": poly.get("pdbx_strand_id"),
            "polymer_type": poly.get("rcsb_entity_polymer_type"),
            "entity_type": poly.get("type"),
            "sequence": sequence,
            "sequence_length": len(sequence) if sequence else 0,
            "annotations": annotations,
            "source_organisms": organisms,
        }

    @staticmethod
    def _entity_sort_key(record: Dict[str, Any]):
        """Order records by their numeric entity suffix (RCSB returns 3, 2, 1)."""
        entity_id = record.get("entity_id") or ""
        suffix = entity_id.rsplit("_", 1)[-1]
        return (0, int(suffix)) if suffix.isdigit() else (1, 0)

    def _get_all_polymer_entities(self, pdb_id: str) -> Dict[str, Any]:
        """Every polymer entity of one PDB entry.

        A caller who names only a PDB entry is asking about the entry, and
        reading entity 1 alone answers a different question: 1TUP's entity 1 is
        a 21-nucleotide DNA strand, and the p53 protein the entry is known for
        is entity 3 of 3. Returning entity 1 as the answer handed back the wrong
        molecule with no sign that two more existed.
        """
        entry_id = pdb_id.upper().strip()
        query_str = f"""{{
            entries(entry_ids: ["{entry_id}"]) {{
                rcsb_id
                polymer_entities {{{self._ENTITY_SELECTION}}}
            }}
        }}"""

        result = self._execute_graphql(query_str)
        if "error" in result:
            return result

        entries = result.get("data", {}).get("entries") or []
        entry = next((e for e in entries if e), None)
        if entry is None:
            return {
                "status": "error",
                "error": f"PDB entry '{entry_id}' not found in RCSB",
            }

        polymer_list = sorted(
            (
                self._polymer_record(entity)
                for entity in (entry.get("polymer_entities") or [])
                if entity
            ),
            key=self._entity_sort_key,
        )

        return {
            "status": "success",
            "data": polymer_list,
            "metadata": {
                "source": "RCSB PDB GraphQL Data API",
                "entry_id": entry.get("rcsb_id") or entry_id,
                "requested_ids": [record["entity_id"] for record in polymer_list],
                "entity_count": len(polymer_list),
                "returned": len(polymer_list),
                "scope": "all polymer entities of the entry",
                "truncated": False,
            },
        }

    def _get_polymer_entity(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get polymer entity details (sequence, annotations, etc.)."""
        entity_ids = arguments.get("entity_ids")
        pdb_id = arguments.get("pdb_id")
        entity_num = arguments.get("entity_num")

        if isinstance(entity_ids, str):
            entity_ids = [e.strip() for e in entity_ids.split(",") if e.strip()]

        if not entity_ids and pdb_id:
            # Only an entry was named: answer about the whole entry.
            if entity_num is None:
                return self._get_all_polymer_entities(pdb_id)
            entity_ids = [f"{pdb_id.upper().strip()}_{entity_num}"]

        if not entity_ids:
            return {
                "status": "error",
                "error": "pdb_id or entity_ids parameter is required (e.g., pdb_id='4HHB' or entity_ids='4HHB_1,4HHB_2')",
            }

        ids_str = '", "'.join(entity_ids)
        query_str = f"""{{
            polymer_entities(entity_ids: ["{ids_str}"]) {{{self._ENTITY_SELECTION}}}
        }}"""

        result = self._execute_graphql(query_str)
        if "error" in result:
            return result

        entities = result.get("data", {}).get("polymer_entities", [])
        if not entities:
            return {
                "status": "success",
                "data": [],
                "metadata": {
                    "source": "RCSB PDB GraphQL Data API",
                    "requested_ids": entity_ids,
                    "returned": 0,
                },
            }

        polymer_list = [
            self._polymer_record(entity) for entity in entities if entity is not None
        ]

        return {
            "status": "success",
            "data": polymer_list,
            "metadata": {
                "source": "RCSB PDB GraphQL Data API",
                "requested_ids": entity_ids,
                "returned": len(polymer_list),
                "scope": "the named polymer entities only",
            },
        }
