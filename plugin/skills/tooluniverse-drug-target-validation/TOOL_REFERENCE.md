# Drug Target Validation - Tool Reference

Verified tool parameters, known corrections, fallback chains, and modality-specific tool guidance.

---

## Known Parameter Corrections

| Tool | WRONG Parameter | CORRECT Parameter |
|------|-----------------|-------------------|
| `ensembl_lookup_gene` | `id` | `gene_id` (+ `species="homo_sapiens"` REQUIRED) |
| `Reactome_map_uniprot_to_pathways` | `id` | `uniprot_id` |
| `ensembl_get_xrefs` | `gene_id` | `id` |
| `GTEx_get_median_gene_expression` | `operation="median"` | `gencode_id` (`operation` is filled in) |
| `OpenTargets_*` | `ensemblID` (uppercase) | `ensemblId` (camelCase) |
| `OpenTargets_get_publications_*` | `ensemblId` | `entityId` |
| `OpenTargets_get_associated_drugs_by_target_ensemblID` | `ensemblId` + `size` | `ensemblId` only; every row comes back |
| `MyGene_query_genes` | `q` | `query` |
| `PubMed_search_articles` | returns a plain list | returns a dict whose data key holds the articles |
| `UniProt_get_function_by_accession` | returns a dict or plain strings | returns a list of dicts, each with a value key |
| `HPA_get_rna_expression_by_source` | `ensembl_id` | `gene_name` + `source_type` + `source_name` (ALL required) |
| `drugbank_get_safety_*` | simple params | `query`, `case_sensitive`, `exact_match`, `limit` (ALL required) |

---

## Verified Tool Parameters (Quick Reference)

| Tool | Parameters | Notes |
|------|-----------|-------|
| `ensembl_lookup_gene` | `gene_id`, `species` | species="homo_sapiens" REQUIRED; response wrapped in `{status, data, url, content_type}` |
| `OpenTargets_get_*_by_ensemblID` | `ensemblId` | camelCase, NOT ensemblID |
| `OpenTargets_get_publications_by_target_ensemblID` | `entityId` | NOT ensemblId |
| `OpenTargets_get_associated_drugs_by_target_ensemblID` | `ensemblId` | No `size`; every row comes back |
| `OpenTargets_target_disease_evidence` | `efoId`, `ensemblId` | Both REQUIRED |
| `GTEx_get_median_gene_expression` | `gencode_id` | Versioned ID, e.g. ENSG00000146648.17 |
| `HPA_get_rna_expression_by_source` | `gene_name`, `source_type`, `source_name` | ALL 3 required |
| `PubMed_search_articles` | `query`, `limit` | Articles are under the data key |
| `UniProt_get_function_by_accession` | `accession` | Returns a list of dicts, each with a value key |
| `alphafold_get_prediction` | `qualifier` | UniProt accession; `uniprot_id` and `accession` work too |
| `drugbank_get_safety_*` | `query`, `case_sensitive`, `exact_match`, `limit` | ALL required |
| `STRING_get_protein_interactions` | `protein_ids`, `species` | protein_ids is array; species=9606 |
| `Reactome_map_uniprot_to_pathways` | `uniprot_id` | NOT id |
| `ChEMBL_get_target_activities` | `target_chembl_id__exact` | Note double underscore |
| `search_clinical_trials` | `query_term` | optional, like every other parameter of this tool |
| `gnomad_get_gene_constraints` | `gene_symbol` | NOT gene_id |
| `DepMap_get_gene_dependencies` | `gene_symbol` | NOT gene_id |
| `BindingDB_get_ligands_by_uniprot` | `uniprot_id`, `affinity_cutoff` | affinity in nM |
| `Pharos_get_target` | `gene` or `uniprot` | Both optional but need one |

---

## Fallback Chains

When a primary tool fails, use these fallbacks in order:

| Primary Tool | Fallback 1 | Fallback 2 | If All Fail |
|--------------|------------|------------|-------------|
| `OpenTargets_get_diseases_phenotypes_*` | `CTD_get_gene_diseases` | PubMed search | Note in report |
| `GTEx_get_median_gene_expression` (versioned) | GTEx (unversioned) | `HPA_search_genes_by_query` | Document gap |
| `ChEMBL_get_target_activities` | `BindingDB_get_ligands_by_uniprot` | `DGIdb_get_gene_info` | Note in report |
| `gnomad_get_gene_constraints` | `OpenTargets_get_target_constraint_info_*` | - | Note as unavailable |
| `Reactome_map_uniprot_to_pathways` | `OpenTargets_get_target_gene_ontology_*` | - | Use GO only |
| `STRING_get_protein_interactions` | `intact_get_interactions` | `OpenTargets interactions` | Note in report |
| `ProteinsPlus_predict_binding_sites` | `alphafold_get_prediction` | Literature pockets | Note as limited |

---

## Modality-Specific Tool Focus

### Small Molecule
- Emphasize: binding pockets, ChEMBL compounds, Lipinski compliance
- Key tractability: OpenTargets SM tractability bucket
- Structure: co-crystal structures with small molecule ligands
- Chemical matter: IC50/Ki/Kd data from ChEMBL/BindingDB

### Antibody
- Emphasize: extracellular domains, cell surface expression, glycosylation
- Key tractability: OpenTargets AB tractability bucket
- Structure: ectodomain structures, epitope mapping
- Expression: surface expression in disease vs normal tissue

### PROTAC
- Emphasize: intracellular targets, surface lysines, E3 ligase proximity
- Key tractability: OpenTargets PROTAC tractability
- Structure: full-length structures for linker design
- Chemical matter: known binders + E3 ligase binders
- **Existing degrader precedent (PROTAC-DB 3.0)**: before assuming a target has no PROTAC chemical matter, check `ProtacDB_search_targets(target_name=..., uniprot_id=...)` — if the target already has entries (446+ unique targets covered), it's *validated tractable* by the PROTAC modality, not just theoretically favorable. Pull specific compounds with `ProtacDB_search_protacs(target=..., e3_ligase=...)` (filter by E3 ligase — CRBN and VHL are the two most common; a target with degraders reported against both is a stronger signal than one warhead/ligase pair only) and get full structural/potency detail (DC50, Dmax, cell line, warhead SMILES, linker, E3 ligand) with `ProtacDB_get_protac(protac_id=...)`. Live-verified real example: `ProtacDB_search_targets(target_name="BRD4")` returns UniProt `O60885`; `ProtacDB_search_protacs(target="BRD4")` returns real degrader entries with `smiles_canonical`, `dc50`, `dmax` fields. Absence of PROTAC-DB entries is not proof a target is undruggable by this modality — it may just mean no one has published a degrader yet; treat it as "no precedent found," not "infeasible."

---

## Phase-by-Phase Tool Lists

### Phase 0: Target Disambiguation
- `MyGene_query_genes` - initial ID resolution
- `UniProt_get_entry_by_accession` - protein details
- `ensembl_lookup_gene` - Ensembl ID + version
- `ensembl_get_xrefs` - cross-references
- `OpenTargets_get_target_id_description_by_name` - OT target info
- `ChEMBL_search_targets` - ChEMBL target ID
- `UniProt_get_function_by_accession` - function summary
- `UniProt_get_alternative_names_by_accession` - collision detection

### Phase 1: Disease Association
- `OpenTargets_get_diseases_phenotypes_by_target_ensembl` - disease associations
- `OpenTargets_get_disease_id_description_by_name` - disease ID lookup
- `OpenTargets_target_disease_evidence` - detailed evidence
- `OpenTargets_get_evidence_by_datasource` - evidence by source
- `gwas_get_snps_for_gene` - GWAS associations
- `gwas_search_studies` - GWAS studies
- `gnomad_get_gene_constraints` - genetic constraint (pLI, LOEUF)
- `PubMed_search_articles` - literature evidence
- `OpenTargets_get_publications_by_target_ensemblID` - OT publications

### Phase 2: Druggability
- `OpenTargets_get_target_tractability_by_ensemblID` - tractability
- `OpenTargets_get_target_classes_by_ensemblID` - target classification
- `Pharos_get_target` - target development level (TDL)
- `DGIdb_get_gene_druggability` - druggability categories
- `alphafold_get_prediction` / `alphafold_get_summary` - structure prediction
- `ProteinsPlus_predict_binding_sites` - pocket detection
- `OpenTargets_get_chemical_probes_by_target_ensemblID` - chemical probes

#### Phase 2b: Kinase targets only (KLIFS)
- `KLIFS_list_kinases` - find KLIFS kinase ID by group/species (params: `kinase_group`, `species`, both optional)
- `KLIFS_get_kinase` - family/group, UniProt/IUPHAR IDs, 80-residue pocket sequence (param: `kinase_ID` int, from `KLIFS_list_kinases`)
- `KLIFS_get_structures` - all crystal structures with DFG-in/out and alphaC-in/out conformation, ligand, resolution, quality score (param: `kinase_ID`)
- `KLIFS_get_structures_by_pdb` - same annotation, looked up by PDB code(s) (param: `pdb_codes`, comma-separated string, e.g. `"4hjo,3mvh"`)
- `KLIFS_get_ligands` - all co-crystallized inhibitors for the kinase with SMILES/InChIKey (param: `kinase_ID`)

### Phase 3: Chemical Matter
- `ChEMBL_search_targets` / `ChEMBL_get_target_activities` - bioactivity
- `BindingDB_get_ligands_by_uniprot` - binding data
- `PubChem_search_assays_by_target_gene` - HTS assays
- `PubChem_get_assay_summary` / `PubChem_get_assay_active_compounds` - assay details
- `OpenTargets_get_associated_drugs_by_target_ensemblID` - known drugs
- `ChEMBL_search_mechanisms` - drug mechanisms
- `DGIdb_get_gene_info` - drug-gene interactions

### Phase 4: Clinical Precedent
- `FDA_get_mechanism_of_action_by_drug_name` - FDA MoA
- `FDA_get_indications_by_drug_name` - FDA indications
- `drugbank_get_targets_by_drug_name_or_drugbank_id` - DrugBank targets
- `drugbank_get_safety_by_drug_name_or_drugbank_id` - DrugBank safety
- `search_clinical_trials` - active trials
- `OpenTargets_get_drug_warnings_by_chemblId` - drug warnings
- `OpenTargets_get_drug_adverse_events_by_chemblId` - adverse events

### Phase 5: Safety
- `OpenTargets_get_target_safety_profile_by_ensemblID` - safety profile
- `GTEx_get_median_gene_expression` - tissue expression
- `HPA_search_genes_by_query` / `HPA_get_comprehensive_gene_details_by_ensembl_id` - HPA expression
- `OpenTargets_get_biological_mouse_models_by_ensemblID` - KO phenotypes
- `gnomad_get_gene_constraints` - essentiality proxy
- `FDA_get_adverse_reactions_by_drug_name` - ADRs
- `FDA_get_warnings_and_cautions_by_drug_name` / `FDA_get_boxed_warning_info_by_drug_name` - warnings
- `OpenTargets_get_target_homologues_by_ensemblID` - paralogs

### Phase 6: Pathway Context
- `Reactome_map_uniprot_to_pathways` / `Reactome_get_pathway` - pathways
- `STRING_get_protein_interactions` - PPI network
- `intact_get_interactions` - experimental PPI
- `OpenTargets_get_target_interactions_by_ensemblID` - OT interactions
- `OpenTargets_get_target_gene_ontology_by_ensemblID` - GO terms
- `GO_get_annotations_for_gene` - GO annotations
- `STRING_functional_enrichment` - enrichment analysis

### Phase 7: Validation Evidence
- `DepMap_get_gene_dependencies` - essentiality screen
- `PubMed_search_articles` - functional studies literature
- `CTD_get_gene_diseases` - gene-disease associations

### Phase 8: Structural Insights
- `UniProt_get_entry_by_accession` - PDB cross-references
- `get_protein_metadata_by_pdb_id` / `pdbe_get_entry_summary` - PDB metadata
- `pdbe_get_entry_quality` / `pdbe_get_entry_experiment` - quality metrics
- `alphafold_get_prediction` / `alphafold_get_summary` - AlphaFold
- `ProteinsPlus_predict_binding_sites` - binding pockets
- `ProteinsPlus_generate_interaction_diagram` - interaction diagrams
- `InterPro_get_protein_domains` / `InterPro_get_domain_details` - domains

### Phase 9: Literature Deep Dive
- `PubMed_search_articles` - collision-aware searches
- `EuropePMC_search_articles` - broader coverage
- `openalex_search_works` - citation metrics
