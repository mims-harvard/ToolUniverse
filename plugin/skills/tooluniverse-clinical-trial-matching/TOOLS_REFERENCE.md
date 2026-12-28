# Clinical Trial Matching - Tools Reference

## Summary

This skill uses **40+ ToolUniverse tools** across 10 categories to perform comprehensive clinical trial matching.

## Tool Inventory

### Clinical Trial Tools (13 total, 11 primary)

| Tool | Purpose | Key Parameters | Response |
|------|---------|---------------|----------|
| `search_clinical_trials` | Main trial search | `query_term`, `condition`, `intervention`, `pageSize` (none required) | `{studies, nextPageToken, total_count}` |
| `ClinicalTrials_search_studies` | Alternative search | `condition`, `intervention`, `page_size` | `{total_count, studies}` |
| `ClinicalTrials_get_study` | Full trial details | `nct_id` (REQ) | Full study object |
| `get_clinical_trial_eligibility_criteria` | Eligibility text | `nct_ids` (REQ array), `eligibility_criteria` (REQ) | `[{NCT ID, eligibility_criteria}]` |
| `get_clinical_trial_locations` | Site locations | `nct_ids` (REQ array), `location` (REQ) | `[{NCT ID, locations}]` |
| `get_clinical_trial_descriptions` | Title/summary | `nct_ids` (REQ array), `description_type` (REQ) | `[{NCT ID, brief_title, ...}]` |
| `get_clinical_trial_status_and_dates` | Status/dates | `nct_ids` (REQ array), `status_and_date` (REQ) | `[{NCT ID, overall_status, dates}]` |
| `get_clinical_trial_conditions_and_interventions` | Interventions | `nct_ids` (REQ array), `condition_and_intervention` (REQ) | `[{NCT ID, condition, arm_groups, interventions}]` |
| `get_clinical_trial_outcome_measures` | Outcomes | `nct_ids` (REQ array), `outcome_measures` | `[{NCT ID, outcomes}]` |
| `extract_clinical_trial_outcomes` | Result data | `nct_ids` (REQ array) | Outcome result data |
| `extract_clinical_trial_adverse_events` | AE data | `nct_ids` (REQ array) | Adverse event data |

### OpenTargets Tools (10 primary)

| Tool | Purpose | Key Parameters |
|------|---------|---------------|
| `OpenTargets_get_disease_id_description_by_name` | Resolve disease | `diseaseName` |
| `OpenTargets_get_target_id_description_by_name` | Resolve target | `targetName` |
| `OpenTargets_get_drug_id_description_by_name` | Resolve drug | `drugName` |
| `OpenTargets_get_drug_mechanisms_of_action_by_chemblId` | Drug MoA | `chemblId` |
| `OpenTargets_get_associated_drugs_by_target_ensemblID` | Drugs for target | `ensemblId` |
| `OpenTargets_get_associated_drugs_by_disease_efoId` | Drugs for disease | `efoId` |
| `OpenTargets_get_approved_indications_by_drug_chemblId` | Approved indications | `chemblId` |
| `OpenTargets_get_drug_approval_status_by_chemblId` | Approval status | `chemblId` |
| `OpenTargets_target_disease_evidence` | Target-disease evidence | `ensemblId`, `efoId`, `size` |
| `OpenTargets_get_drug_description_by_chemblId` | Drug description | `chemblId` |

### CIViC Tools (6 primary)

| Tool | Purpose | Key Parameters |
|------|---------|---------------|
| `civic_get_variants_by_gene` | Gene variants | `gene_id` (CIViC int), `limit` |
| `civic_get_variant` | Variant details | `variant_id` |
| `civic_search_evidence_items` | Evidence search | `molecular_profile`, `disease`, `therapy`, `limit` |
| `civic_search_therapies` | Therapy search | `query`, `limit` |
| `civic_search_diseases` | Disease search | `query`, `limit` |
| `civic_get_molecular_profile` | Molecular profile | `molecular_profile_id` |

### FDA Tools (5 primary)

| Tool | Purpose | Key Parameters |
|------|---------|---------------|
| `fda_pharmacogenomic_biomarkers` | Biomarker-drug list | (none) |
| `FDA_get_indications_by_drug_name` | Drug indications | `drug_name`, `limit` |
| `FDA_get_mechanism_of_action_by_drug_name` | Drug MoA | `drug_name`, `limit` |
| `FDA_get_clinical_studies_info_by_drug_name` | Clinical studies | `drug_name`, `limit` |
| `FDA_get_adverse_reactions_by_drug_name` | Drug safety | `drug_name`, `limit` |

### Gene/Disease Resolution Tools (4 primary)

| Tool | Purpose | Key Parameters |
|------|---------|---------------|
| `MyGene_query_genes` | Gene ID resolution | `query`, `species` |
| `ols_search_efo_terms` | Disease ontology | `query`, `rows` |
| `ols_get_efo_term` | Term details | `obo_id` (e.g. EFO:0000305) or `iri` |
| `ols_get_efo_term_children` | Sub-diseases | `obo_id` (e.g. EFO:0000305) or `iri` |

### Drug Information Tools (4 primary)

| Tool | Purpose | Key Parameters |
|------|---------|---------------|
| `drugbank_get_targets_by_drug_name_or_drugbank_id` | Drug targets | `query`, `case_sensitive`, `exact_match`, `limit` (ALL REQ) |
| `drugbank_get_indications_by_drug_name_or_drugbank_id` | Drug indications | `query`, `case_sensitive`, `exact_match`, `limit` (ALL REQ) |
| `ChEMBL_search_drugs` | Drug search | `query`, `limit` |
| `ChEMBL_get_drug_mechanisms` | Drug mechanisms | `drug_chembl_id` |

### Literature Tools (2 primary)

| Tool | Purpose | Key Parameters |
|------|---------|---------------|
| `PubMed_search_articles` | Literature search | `query`, `max_results` |
| `openalex_literature_search` | Literature search | `query`, `limit` |

### PharmGKB Tools (2 primary)

| Tool | Purpose | Key Parameters |
|------|---------|---------------|
| `PharmGKB_search_genes` | Gene pharmacogenomics | `query` |
| `PharmGKB_get_clinical_annotations` | Clinical annotations | `annotation_id` (gene and drug names are not supported) |

## Critical Parameter Notes

1. **DrugBank tools**: only `query` is required; `case_sensitive`, `exact_match` and `limit` are optional
2. **`search_clinical_trials`**: nothing is required. `condition` alone is enough for a disease-only search; it maps to the API's `query.cond` on its own
3. **`ClinicalTrials_search_studies`**: `query_cond`, `query_intr` and `query_term`; an `action` parameter is refused
4. **`ClinicalTrials_get_study`**: `nct_id` is the only parameter you need
5. **CIViC `civic_search_variants`**: Does NOT filter by query - returns alphabetically
6. **CIViC `civic_get_variants_by_gene`**: Takes CIViC gene ID (integer), NOT gene symbol
7. **OpenTargets drug lookup**: Use `drugName` (NOT `genericName`)
8. **Batch clinical trial tools**: Accept arrays of NCT IDs
9. **`fda_pharmacogenomic_biomarkers`**: Takes no parameters

## Response Structure Cheat Sheet

Most tools answer `{status, data, metadata}`; the shapes below are complete.

```
search_clinical_trials:
  {data: {studies: [{NCT ID, brief_title, brief_summary, overall_status, condition: [], phase: []}], nextPageToken, total_count}}

ClinicalTrials_search_studies:
  {data: {studies: [{nct_id, brief_title, status, conditions: [], locations: []}], total_count, next_page_token}}

ClinicalTrials_get_study:
  {data: {nct_id, brief_title, status, eligibility_criteria, interventions: [], locations: []}}

get_clinical_trial_eligibility_criteria:
  {data: [{NCT ID, eligibility_criteria: "Inclusion Criteria:\n...\nExclusion Criteria:\n..."}]}

get_clinical_trial_locations:
  {data: [{NCT ID, locations: [{facility, city, state, country}]}]}

get_clinical_trial_conditions_and_interventions:
  {data: [{NCT ID, condition: [], arm_groups: [{label, type, description, interventionNames}], interventions: [{type, name, description}]}]}

get_clinical_trial_status_and_dates:
  {data: [{NCT ID, overall_status, start_date, primary_completion_date, completion_date}]}

OpenTargets_get_drug_mechanisms_of_action_by_chemblId:
  {data: {drug: {id, name, mechanismsOfAction: {rows: [{mechanismOfAction, actionType, targetName, targets: [{id, approvedSymbol}]}]}}}}

OpenTargets_get_associated_drugs_by_target_ensemblID:
  {data: {target: {id, approvedSymbol, drugAndClinicalCandidates: {count, rows: [{maxClinicalStage, diseases: [{disease: {id, name}}], drug: {id, name, drugType, maximumClinicalStage, mechanismsOfAction: {rows: [{mechanismOfAction, actionType, targets: [{id, approvedSymbol}]}]}}}]}}}}
  # drug.maximumClinicalStage == "APPROVAL": approved for at least one disease, not said which.
  # The row's own maxClinicalStage covers this target only and misses approved drugs (osimertinib on EGFR: PHASE_4).

fda_pharmacogenomic_biomarkers:
  {count, shown, results: [{Drug, TherapeuticArea, Biomarker, LabelingSection}]}

MyGene_query_genes:
  {data: {hits: [{symbol, entrezgene, ensembl: {gene} or [{gene}], name}]}}

PubMed_search_articles:
  {data: [{pmid, title, authors, journal, pub_date}]}
```
