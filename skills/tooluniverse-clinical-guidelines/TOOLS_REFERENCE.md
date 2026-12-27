# Clinical Guidelines Tools - Quick Reference

Parameters and answers of the guideline tools, by JSON config file.

---

## unified_guideline_tools.json

### WHO_Guidelines_Search
- **Parameters**: `query` (str, required), `limit` (int, required)
- **Returns**: envelope `{status, data: [...], metadata: {total, retrieved, returned, truncated}}`; rows `{title, url, description, content, source}`
- **Note**: Answers from a WHO health-topic page when the query names one, otherwise from a WHO IRIS text search; there is no generic fallback, so an empty `data` means WHO has nothing matching

### WHO_Guideline_Full_Text
- **Parameters**: `url` (str, required)
- **Returns**: dict with guideline text (or PDF link)

### CMA_Guidelines_Search
- **Parameters**: `query` (str, required), `limit` (int, required)
- **Returns**: list of `{title, url, description, content, date}`

### SIGN_search_guidelines
- **Parameters**: `query` (str, required — NOT `q`), `limit` (int, optional)
- **Returns**: list of `{number, title, topic, published, url}`

### SIGN_list_guidelines
- **Parameters**: `topic` (str, optional — one of SIGN's topic names, e.g. `'Cardiovascular'`, `'Eye'`; an unknown topic returns an error listing them), `limit` (int, optional)
- **Returns**: list of SIGN guidelines

### CTFPHC_list_guidelines
- **Parameters**: `limit` (int, optional)
- **Returns**: list of `{title, url, year}`

### CTFPHC_search_guidelines
- **Parameters**: `query` (str, required — NOT `q`), `limit` (int, optional)
- **Returns**: list of `{title, url, year}`

### TRIP_Database_Guidelines_Search
- **Parameters**: `query` (str, required), `limit` (int, required), `search_type` (str, required — must be `'guidelines'`)
- **Returns**: envelope `{status, data: [...], metadata: {total, retrieved, returned, truncated}}`; rows `{title, url, description, content, publication}`

### OpenAlex_Guidelines_Search
- **Parameters**: `query` (str, required), `limit` (int, required), `year_from` (int, **optional**), `year_to` (int, **optional**)
- **Returns**: envelope `{status, data: [...], metadata: {total, retrieved, returned, truncated}}`; rows `{title, authors, institutions, year, doi}`

### EuropePMC_Guidelines_Search
- **Parameters**: `query` (str, required), `limit` (int, required)
- **Returns**: envelope `{status, data: [...], metadata: {total, retrieved, returned, truncated}}`; rows `{title, pmid, pmcid, doi, authors, abstract, publication_type}`

### PubMed_Guidelines_Search
- **Parameters**: `query` (str, required), `limit` (int, optional); set `NCBI_API_KEY` in the environment for higher rate limits
- **Returns**: envelope `{status, data: [...], metadata: {total, retrieved, returned, truncated}}`; rows `{title, pmid, abstract, publication_types}`

### NICE_Clinical_Guidelines_Search
- **Parameters**: `query` (str, required), `limit` (int, required)
- **Returns**: envelope `{status, data: [...], metadata: {total, retrieved, returned, truncated}}`; rows `{title, url, summary, content, date}`

### NICE_Guideline_Full_Text
- **Parameters**: `url` (str, required)
- **Returns**: dict with guideline text (may be empty; try `.../chapter/Recommendations` URL)

---

## cpic_tools.json

All CPIC tools return **dict-wrapped**: under `data`. It is a list, except for `CPIC_get_recommendations`.

### CPIC_get_gene_info
- **Parameters**: `gene` (str, required)
- **Returns**: dict `{data: [{symbol, chr, ensemblid, ncbiid, clinpgxid, ...}]}`
- **Example**: `CPIC_get_gene_info(gene='CYP2D6')`

### CPIC_get_gene_drug_pairs
- **Parameters**: `genesymbol` (str, required)
- **Returns**: dict `{data: [{genesymbol, drugid, drug: {name}, guidelineid, cpiclevel, clinpgxlevel, pgxtesting, usedforrecommendation}, ...]}`
- **Note**: `cpiclevel` A/B/C/D — A = strongest evidence

### CPIC_list_guidelines
- **Parameters**: `gene` (str, optional), `drug` (str, optional)
- **Returns**: dict `{data: [{id, name, url, genes, clinpgxid, drug}, ...]}`
- **Use**: Find the `id` (the `guideline_id`) for calling `CPIC_get_recommendations`

### CPIC_get_recommendations
- **Parameters**: `guideline_id` (int, required — NOT `genesymbol`), `limit` (int, optional)
- **Returns**: dict `{data: {recommendations: [{drugrecommendation, classification, phenotypes, implications, activityscore, population, drug, ...}], count, total_count, offset}}`
- **⚠️ CRITICAL**: Parameter is `guideline_id` (integer from CPIC_list_guidelines), NOT gene symbol
- **Note**: Returns duplicate records per allele combo — deduplicate by phenotype before presenting
- **Example**: `CPIC_get_recommendations(guideline_id=100416, limit=20)`

### CPIC_get_alleles
- **Parameters**: `genesymbol` (str, required), `limit` (int, optional)
- **Returns**: dict `{data: [{name, clinicalfunctionalstatus, activityvalue, frequency, ...}, ...]}`
- **⚠️ Use `clinicalfunctionalstatus`** — not `functionalstatus` (always null)

### CPIC_get_drug_info
- **Parameters**: `name` (str, required)
- **Returns**: dict `{data: [{name, drugid, rxnormid, drugbankid, atcid, guidelineid, ...}], count}` — a list, also for one drug
- **Example**: `CPIC_get_drug_info(name='codeine')`

### CPIC_search_gene_drug_pairs
- **Parameters**: `genesymbol` (str, a gene symbol; `'eq.CYP2D6'` works too), `cpiclevel` (str, optional), `limit` (int, optional)
- **Returns**: dict `{data: [...]}`, rows as in `CPIC_get_gene_drug_pairs`
- **Example**: `CPIC_search_gene_drug_pairs(genesymbol='CYP2D6', limit=5)`

### CPIC_list_drugs
- **Parameters**: `limit` (int, optional), `offset` (int, optional)
- **Returns**: dict `{data: [{name, guidelineid}, ...]}`

### CPIC_list_pgx_genes
- **Parameters**: none
- **Returns**: dict `{data: [{symbol, chr, ensemblid, ncbiid, lookupmethod, ...}, ...], count}`

---

## ada_aha_nccn_tools.json

### ADA_list_standards_sections
- **Parameters**: none
- **Returns**: list of ADA Standards of Care sections with PMIDs

### ADA_search_standards
- **Parameters**: `query` (str, required), `limit` (int, required)
- **Returns**: list of `{title, ...}`
- **Note**: Use broad medical terms. Filter: `'[corp] American Diabetes Association'[Author]`

### ADA_get_standards_section
- **Parameters**: `pmid` (str, required; from `ADA_list_standards_sections`)
- **Returns**: dict with abstract; `full_text_snippet` where PMC gives the text, else `full_text_error`

### AHA_ACC_search_guidelines
- **Parameters**: `query` (str, required), `limit` (int, required)
- **Returns**: list directly — `[{title, ...}]`
- **Example**: `AHA_ACC_search_guidelines(query='heart failure management', limit=5)`

### AHA_list_guidelines
- **Parameters**: `limit` (int, required)
- **Returns**: list of recent AHA guidelines

### ACC_list_guidelines
- **Parameters**: `limit` (int, required)
- **Returns**: list of recent ACC guidelines

### AHA_ACC_get_guideline
- **Parameters**: `pmid` (str, required)
- **Returns**: dict with abstract; `full_text_snippet` where the paper is open access (`is_open_access`)

### NCCN_list_patient_guidelines
- **Parameters**: `limit` (int, required)
- **Returns**: list of `{cancer_type, url, category}`
- **⚠️ Field is `cancer_type`**, NOT `title`

### NCCN_search_guidelines
- **Parameters**: `query` (str, required), `limit` (int, required)
- **Returns**: list of JNCCN PubMed abstracts
- **Note**: Returns PubMed articles about NCCN guidelines, not proprietary guideline text

### NCCN_get_patient_guideline
- **Parameters**: `url` (str, required — full URL string)
- **Returns**: dict with patient guideline text
- **⚠️ CRITICAL**: Pass full URL, NOT integer ID
- **Example**: `NCCN_get_patient_guideline(url='https://www.nccn.org/patientresources/patient-resources/guidelines-for-patients/guidelines-for-patients-details?patientGuidelineId=61')`

---

## clinical_guidelines_tools.json

### NCI_get_drug_by_name
- **Parameters**: `drug_name` (str, required; the full name in the NCI Drug Dictionary, e.g. `'imatinib mesylate'`)

### NCI_expand_drugs_by_letter
- **Parameters**: `letter` (str, required), `size` (int, optional), `from` (int, optional)

### MAGICapp_list_guidelines
- **Parameters**: `query` (str, optional), `language` (str, optional), `limit` (int, optional), `offset` (int, optional)
- **Returns**: dict → `r.get('data', [])` gives list of `{name, guidelineId, ...}`
- **⚠️ Field is `name`**, NOT `title`

### MAGICapp_get_guideline
- **Parameters**: `guideline_id` (int, required; `guidelineId` in the list)
- **Returns**: dict → `r.get('data', {})` gives guideline details

### MAGICapp_get_recommendations
- **Parameters**: `guideline_id` (int, required; `guidelineId` in the list)
- **Returns**: dict → `r.get('data', [])` gives list of recommendations

### MAGICapp_get_sections
- **Parameters**: `guideline_id` (int, required; `guidelineId` in the list)
- **Returns**: dict → `r.get('data', [])` gives list of sections

---

## Quick Decision Guide

| Clinical question type | Start with |
|------------------------|------------|
| General disease guideline | NICE + TRIP + EuropePMC |
| UK-specific | NICE + SIGN |
| Canadian | CMA + CTFPHC |
| International | EuropePMC + OpenAlex |
| Cardiology | AHA_ACC_search_guidelines + AHA_list_guidelines |
| Oncology | NCCN_search_guidelines + NCCN_list_patient_guidelines |
| Diabetes | ADA_list_standards_sections + ADA_search_standards |
| Pharmacogenomics | CPIC workflow (gene_info → drug_pairs → list_guidelines → recommendations) |
| Living/current | MAGICapp_list_guidelines |
| Cancer drug definitions | NCI_get_drug_by_name (not a guideline) |
