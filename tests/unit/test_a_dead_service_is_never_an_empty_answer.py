"""When no service answers, no tool may report success with nothing in it.

"Down" read as "there is none" is the most harmful thing a lookup can say: a
gene without variants, a drug without interactions. Every tool that sends a
request runs its first example twice, offline: with each request refused
(HTTP 500), and with each request answered by a web page and HTTP 200, which is
what a maintenance notice, a bot check or a login wall looks like to a program.

The lists hold the tools that failed when this check was written. Remove a tool
once it is fixed; do not add one.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

HERE = Path(__file__).resolve().parent

# Empty, and meant to stay that way. HTTP 500 on every request leaves nothing
# to interpret, so a tool that still reports success with nothing in it is
# wrong whatever the service is. Measured on 2026-12-28 over 2,498 tools that
# sent a request: none. The ten names that used to be here were seven already
# fixed and three fixed alongside this measurement (InterProScan_get_job_results,
# PubChemTox_get_acute_effects, dynamic_package_discovery).
EMPTY_WHEN_REFUSED: set = set()

EMPTY_WHEN_ANSWERED_BY_A_WEB_PAGE = set(
    """
    ARCHS4_get_gene_expression
    BridgeDb_attributes
    BridgeDb_search
    BridgeDb_xrefs
    CTFPHC_list_guidelines
    CTFPHC_search_guidelines
    ChIPAtlas_search_datasets
    ClinGen_get_dosage_sensitivity
    ClinGen_get_gene_validity
    ClinGen_search_dosage_sensitivity
    ClinGen_search_gene_validity
    DailyMed_get_spl_by_setid
    DailyMed_parse_adverse_reactions
    DailyMed_parse_clinical_pharmacology
    DailyMed_parse_contraindications
    DailyMed_parse_dosing
    DailyMed_parse_drug_interactions
    DepMap_get_cell_line
    ELM_get_instances
    ELM_get_interaction_domains
    ELM_list_classes
    ENCODE_list_files
    ENCODE_search_biosamples
    ENCODE_search_experiments
    EPA_SRS_get_substance_by_cas
    EPA_SRS_search_substance_by_name
    EuropePMC_get_full_text
    GDC_get_clinical_data
    GDC_get_cnv_data
    GDC_get_gene_expression
    GDC_get_mutation_frequency
    GDC_get_mutation_frequency_by_project
    GDC_get_ssm_by_gene
    GDC_get_survival
    GDC_list_files
    GDC_list_projects
    GDC_search_cases
    HLALigandAtlas_get_donors
    HPA_get_comprehensive_gene_details_by_ensembl_id
    HPA_get_gene_tsv_data_by_ensembl_id
    IMGT_get_sequence
    ISRCTN_get_trial
    ISRCTN_search_trials
    ISRCTN_search_trials_fielded
    InterProScan_get_job_results
    KEGG_convert_ids
    KEGG_find_compound
    KEGG_get_compound
    KEGG_get_disease
    KEGG_get_disease_genes
    KEGG_get_drug
    KEGG_get_drug_targets
    KEGG_get_enzyme
    KEGG_get_gene_pathways
    KEGG_get_module
    KEGG_get_network
    KEGG_get_pathway_genes
    KEGG_get_reaction
    KEGG_get_variant
    KEGG_link_entries
    KEGG_list_brite_hierarchies
    KEGG_search_disease
    KEGG_search_drug
    KEGG_search_network
    KEGG_search_variant
    MGnify_list_analyses
    MGnify_search_studies
    MaveDB_get_variant_scores
    MetaboAnalyst_name_to_id
    MetabolomicsWorkbench_find_studies_by_phenotype
    MetabolomicsWorkbench_get_compound_by_pubchem_cid
    MetabolomicsWorkbench_get_gene_protein
    MetabolomicsWorkbench_get_refmet_info
    MetabolomicsWorkbench_get_study
    MetabolomicsWorkbench_search_by_exact_mass
    MetabolomicsWorkbench_search_by_mz
    MetabolomicsWorkbench_search_compound_by_name
    ModelArchive_get_model_file
    NCCN_list_patient_guidelines
    NCICACTUS_resolve
    NIEHS_ICE_search_chemical
    OBIS_search_occurrences
    OBIS_search_taxa
    Orphanet_get_icd_mapping
    PDB_check_alpha_stereochemistry
    PDB_check_beta_stereochemistry
    PathwayCommons_paths_between
    PubChemTox_get_acute_effects
    PubChem_get_compound_2D_image_by_CID
    PubMed_lookup_article_by_citation
    PubTator3_EntityAutocomplete
    PubTator3_LiteratureSearch
    RNAcentral_get_by_accession
    RNAcentral_get_sequence
    RNAcentral_search
    Reactome_get_database_version
    Reactome_get_entity_compartment
    Reactome_get_entity_events
    Rfam_accession_to_id
    Rfam_get_alignment
    Rfam_get_covariance_model
    Rfam_get_sequence_regions
    Rfam_get_tree_data
    Rfam_id_to_accession
    Rhea_search_by_chebi
    Rhea_search_by_ec
    Rhea_search_reactions
    SIDER_get_drugs_for_side_effect
    SIDER_search_drug
    SIDER_search_side_effect
    SIGNOR_connect_proteins
    SIGNOR_get_interactions
    SIGNOR_get_pathway
    SIGNOR_list_pathways
    SIGN_search_guidelines
    SIMBAD_query_object
    STITCH_get_chemical_protein_interactions
    STITCH_get_interaction_partners
    SwissDock_retrieve_results
    TCDB_search_by_substrate
    TCDB_search_family
    TRIP_Database_Guidelines_Search
    TheraSAbDab_search_therapeutics
    dbPTM_list_ptm_types
    dbfetch_fetch_batch
    dbfetch_fetch_entry
    dbfetch_list_databases
    dynamic_package_discovery
    fda_pharmacogenomic_biomarkers
    get_joint_associated_diseases_by_HPO_ID_list
    nhanes_search_datasets
    re3data_search_repositories
    """.split()
)

# These read web pages, so any page is an answer.
READS_WEB_PAGES = {"get_webpage_title"}


@pytest.mark.timeout(1300)
@pytest.mark.parametrize(
    "mode, known",
    [
        ("refused", EMPTY_WHEN_REFUSED),
        ("web_page", EMPTY_WHEN_ANSWERED_BY_A_WEB_PAGE | READS_WEB_PAGES),
    ],
)
def test_no_tool_reports_an_empty_success(mode, known, tmp_path):
    report = tmp_path / "report.json"
    home = tmp_path / "home"
    home.mkdir()
    run = subprocess.run(
        [
            sys.executable,
            str(HERE / "_run_examples_against_a_dead_service.py"),
            mode,
            str(report),
        ],
        cwd=tmp_path,
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "TOOLUNIVERSE_HOME": str(home),
            "PYTHONPATH": str(HERE.parents[1] / "src"),
            "PYTHONIOENCODING": "utf-8",
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        timeout=1200,
    )
    assert report.exists(), run.stdout[-3000:]
    result = json.loads(report.read_text(encoding="utf-8"))
    assert result["checked"] > 1500, "most tools were not exercised"
    assert not result["unmarked"], 'a failure must carry status "error": ' + json.dumps(
        result["unmarked"], indent=1
    )
    new = {k: v for k, v in result["silent"].items() if k not in known}
    assert not new, (
        "these tools report success although no service answered; return an "
        "error, or say in the answer which part failed: " + json.dumps(new, indent=1)
    )
