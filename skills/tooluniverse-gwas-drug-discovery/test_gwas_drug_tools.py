"""
Phase 2: Tool Testing for GWAS-to-Drug Target Discovery Skill

Tests ALL tools needed for the workflow with known drug targets:
- Type 2 diabetes (TCF7L2 rs7903146 → DPP4 inhibitors)
- Hypercholesterolemia (HMGCR → statins)
- Hypertension (ACE → ACE inhibitors)
"""

from tooluniverse.tools import get_shared_client
from tooluniverse.tools.execute_tool import execute_tool


def fail_on_tool_error(tu):
    """Make a tool error a failure instead of a passing answer.

    A ToolUniverse tool reports an error as a value, so a check like
    ``result is not None`` or ``"data" in result`` counts a failed call as a
    pass. This wraps the one method every call path goes through and turns an
    error answer into an exception, which this script already reports.
    """
    inner = tu.run_one_function

    def checked(function_call, *args, **kwargs):
        result = inner(function_call, *args, **kwargs)
        name = (
            function_call.get("name", "tool")
            if isinstance(function_call, dict)
            else "tool"
        )
        if isinstance(result, dict) and result.get("status") == "error":
            raise AssertionError(f"{name} returned an error: {result.get('error')}")
        return result

    tu.run_one_function = checked
    return tu


# Every tools.* function runs through this one client.
fail_on_tool_error(get_shared_client())


def use_tools(name, **arguments):
    return execute_tool(name, arguments)


def test_gwas_tools():
    """Test GWAS tools for finding genetic associations."""
    print("\n" + "="*80)
    print("PHASE 1: Testing GWAS Tools")
    print("="*80)

    # Test 1: Search associations for Type 2 Diabetes
    print("\n[Test 1] Search GWAS associations for Type 2 Diabetes...")
    result = execute_tool(
        "gwas_search_associations",
        {"disease_trait": "type 2 diabetes", "size": 5}
    )

    if result and 'data' in result and len(result['data']) > 0:
        print(f"✓ Found {len(result['data'])} T2D associations")
        assoc = result['data'][0]
        print(f"  - Top association: p-value={assoc.get('p_value')}")
        print(f"  - Mapped genes: {assoc.get('mapped_genes', [])[:5]}")
        print(f"  - rs_id: {[s.get('rs_id') for s in assoc.get('snp_allele', [])[:3]]}")
    else:
        print("✗ Failed to get T2D associations")
        return False

    # Test 2: Get associations for specific SNP (rs7903146 - TCF7L2)
    print("\n[Test 2] Get associations for rs7903146 (TCF7L2 variant)...")
    result = use_tools(
        "gwas_get_associations_for_snp",
        rs_id="rs7903146",
        size=5
    )

    if result and 'data' in result and len(result['data']) > 0:
        print(f"✓ Found {len(result['data'])} associations for rs7903146")
        traits = [a.get('reported_trait', []) for a in result['data']]
        print(f"  - Associated traits: {traits[:3]}")
    else:
        print("✗ Failed to get rs7903146 associations")
        return False

    # Test 3: Get studies for trait
    print("\n[Test 3] Get GWAS studies for hypercholesterolemia...")
    result = use_tools(
        "gwas_search_studies",
        disease_trait="cholesterol",
        size=5
    )

    if result and 'data' in result and len(result['data']) > 0:
        print(f"✓ Found {len(result['data'])} cholesterol studies")
        study = result['data'][0]
        print(f"  - Study: {study.get('accession_id')}")
        print(f"  - Author: {study.get('first_author', 'N/A')}")
        print(f"  - PubMed: {study.get('pubmed_id', 'N/A')}")
    else:
        print("✗ Failed to get cholesterol studies")
        return False

    # Test 4: Get SNPs for gene
    print("\n[Test 4] Get SNPs mapped to HMGCR (statin target)...")
    result = use_tools(
        "gwas_search_snps",
        mapped_gene="HMGCR",
        size=5
    )

    if result and 'data' in result and len(result['data']) > 0:
        print(f"✓ Found {len(result['data'])} SNPs mapped to HMGCR")
        for snp in result['data'][:3]:
            print(f"  - {snp.get('rs_id')}: {snp.get('functional_class', 'N/A')}")
    else:
        print("✗ Failed to get HMGCR SNPs")
        return False

    print("\n✓ All GWAS tools working!")
    return True


def test_opentargets_genetics_tools():
    """Test Open Targets Genetics tools for fine-mapping and L2G."""
    print("\n" + "="*80)
    print("PHASE 2: Testing Open Targets Genetics Tools (Fine-mapping)")
    print("="*80)

    # Test 1: Search GWAS studies by disease
    print("\n[Test 1] Search GWAS studies for Type 2 Diabetes...")
    result = use_tools(
        "OpenTargets_search_gwas_studies_by_disease",
        diseaseIds=["MONDO_0005148"],  # Type 2 diabetes
        size=5
    )

    if result and 'data' in result:
        studies = result['data'].get('studies', {})
        count = studies.get('count', 0)
        rows = studies.get('rows', [])
        print(f"✓ Found {count} T2D GWAS studies")
        if rows:
            study = rows[0]
            print(f"  - Study: {study.get('id')}")
            print(f"  - Trait: {study.get('traitFromSource')}")
            print(f"  - Sample size: {study.get('nSamples')}")
    else:
        print("✗ Failed to search GWAS studies")
        return False

    # Test 2: Get variant info
    print("\n[Test 2] Get variant info for rs7903146 (10_112998590_C_T)...")
    result = use_tools(
        "OpenTargets_get_variant_info",
        variantId="10_112998590_C_T"
    )

    if result and 'data' in result:
        variant = result['data'].get('variant', {})
        if variant:
            print(f"✓ Variant: {variant.get('id')}")
            print(f"  - rsID: {variant.get('rsIds')}")
            print(f"  - Consequence: {variant.get('mostSevereConsequence', {}).get('label')}")
            print(f"  - Location: chr{variant.get('chromosome')}:{variant.get('position')}")
        else:
            print("✗ No variant data returned")
            return False
    else:
        print("✗ Failed to get variant info")
        return False

    # Test 3: Get credible sets for variant
    print("\n[Test 3] Get credible sets (fine-mapped loci) for rs7903146...")
    result = use_tools(
        "OpenTargets_get_variant_credible_sets",
        variantId="10_112998590_C_T",
        size=5
    )

    if result and 'data' in result:
        variant = result['data'].get('variant', {})
        credible_sets = variant.get('credibleSets', {})
        count = credible_sets.get('count', 0)
        rows = credible_sets.get('rows', [])

        print(f"✓ Found {count} credible sets")
        if rows:
            cs = rows[0]
            print(f"  - Study: {cs.get('studyId')}")
            print(f"  - Fine-mapping method: {cs.get('finemappingMethod')}")

            # L2G predictions
            l2g = cs.get('l2GPredictions', {}).get('rows', [])
            if l2g:
                print(f"  - Top L2G gene: {l2g[0].get('target', {}).get('approvedSymbol')} (score: {l2g[0].get('score')})")
    else:
        print("✗ Failed to get credible sets")
        return False

    print("\n✓ All Open Targets Genetics tools working!")
    return True


def test_opentargets_platform_tools():
    """Test Open Targets Platform tools for target-disease-drug associations."""
    print("\n" + "="*80)
    print("PHASE 3: Testing Open Targets Platform Tools (Target-Drug)")
    print("="*80)

    # Test 1: Get targets associated with disease
    print("\n[Test 1] Get targets associated with Type 2 Diabetes...")
    result = use_tools(
        "OpenTargets_get_associated_targets_by_disease_efoId",
        efoId="MONDO_0005148"  # Type 2 diabetes
    )

    if result and 'data' in result:
        disease = result['data'].get('disease', {})
        targets = disease.get('associatedTargets', {})
        count = targets.get('count', 0)
        rows = targets.get('rows', [])

        print(f"✓ Found {count} targets for T2D")
        if rows:
            for target_data in rows[:5]:
                target = target_data.get('target', {})
                score = target_data.get('score')
                print(f"  - {target.get('approvedSymbol')}: score={score:.3f}")
    else:
        print("✗ Failed to get associated targets")
        return False

    # Test 2: Get drugs associated with disease
    print("\n[Test 2] Get drugs associated with Type 2 Diabetes...")
    result = use_tools(
        "OpenTargets_get_associated_drugs_by_disease_efoId",
        efoId="MONDO_0005148"
    )

    if result and 'data' in result:
        disease = result['data'].get('disease', {})
        drugs = disease.get('drugAndClinicalCandidates', {})
        count = drugs.get('count', 0)
        rows = drugs.get('rows', [])

        print(f"✓ Found {count} drugs for T2D")
        if rows:
            for drug_data in rows[:5]:
                drug = drug_data.get('drug', {})
                # the furthest stage for this disease; drug.maximumClinicalStage is for any disease
                print(f"  - {drug.get('name')}: stage={drug_data.get('maxClinicalStage')}")
    else:
        print("✗ Failed to get associated drugs")
        return False

    # Test 3: Get drug mechanisms
    print("\n[Test 3] Get mechanisms of action for metformin...")
    result = use_tools(
        "OpenTargets_get_drug_chembId_by_generic_name",
        drugName="metformin"
    )

    if result and 'data' in result:
        drugs = result['data'].get('search', {}).get('hits', [])
        if drugs:
            chembl_id = drugs[0].get('id')
            print(f"✓ Found ChEMBL ID: {chembl_id}")

            # Get mechanisms
            result2 = use_tools(
                "OpenTargets_get_drug_mechanisms_of_action_by_chemblId",
                chemblId=chembl_id
            )

            if result2 and 'data' in result2:
                drug = result2['data'].get('drug', {})
                moa = drug.get('mechanismsOfAction', {}).get('rows', [])
                print(f"  - Mechanisms: {len(moa)} found")
                if moa:
                    print(f"    * {moa[0].get('mechanismOfAction')}")
    else:
        print("✗ Failed to get drug mechanisms")
        return False

    # Test 4: Get target tractability
    print("\n[Test 4] Get tractability for TCF7L2...")
    result = use_tools(
        "OpenTargets_get_target_tractability_by_ensemblID",
        ensemblId="ENSG00000148737"  # TCF7L2
    )

    if result and 'data' in result:
        target = result['data'].get('target', {})
        tractability = target.get('tractability', [])
        met = [t for t in tractability if t.get('value')]
        print(f"✓ Tractability data: {len(met)} of {len(tractability)} categories met")
        for category in met:
            print(f"  - {category.get('modality')}: {category.get('label')}")
    else:
        print("✗ Failed to get tractability")
        return False

    print("\n✓ All Open Targets Platform tools working!")
    return True


def test_chembl_tools():
    """Test ChEMBL tools for drug and bioactivity data."""
    print("\n" + "="*80)
    print("PHASE 4: Testing ChEMBL Tools (Drug Database)")
    print("="*80)

    # Test 1: Search drugs
    print("\n[Test 1] Search drugs for diabetes...")
    result = use_tools(
        "ChEMBL_search_drugs",
        query="metformin"
    )

    if result and 'data' in result:
        drugs = result['data'].get('molecules', [])
        print(f"✓ Found {len(drugs)} drugs")
        if drugs:
            drug = drugs[0]
            print(f"  - {drug.get('pref_name')}: {drug.get('molecule_chembl_id')}")
            print(f"  - Max phase: {drug.get('max_phase')}")
    else:
        print("✗ Failed to search drugs")
        return False

    # Test 2: Get drug mechanisms
    print("\n[Test 2] Get drug mechanisms for CHEMBL1431...")
    result = use_tools(
        "ChEMBL_get_drug_mechanisms",
        chembl_id="CHEMBL1431"  # Metformin
    )

    if result and 'data' in result:
        mechanisms = result['data'].get('mechanisms', [])
        print(f"✓ Found {len(mechanisms)} mechanisms")
        if mechanisms:
            mech = mechanisms[0]
            print(f"  - Target: {mech.get('target_chembl_id')}")
            print(f"  - Mechanism: {mech.get('mechanism_of_action')}")
    else:
        print("✗ Failed to get drug mechanisms")
        return False

    # Test 3: Get target activities
    print("\n[Test 3] Get activities for HMGCR target...")
    result = use_tools(
        "ChEMBL_search_targets",
        pref_name__contains="HMGCR"
    )

    if result and 'data' in result:
        targets = result['data'].get('targets', [])
        if targets:
            target_id = targets[0].get('target_chembl_id')
            print(f"✓ Found target: {target_id}")

            # Get activities
            result2 = use_tools(
                "ChEMBL_get_target_activities",
                target_chembl_id=target_id,
                limit=5
            )

            if result2 and 'data' in result2:
                activities = result2['data'].get('activities', [])
                print(f"  - Activities: {len(activities)} found")
    else:
        print("✗ Failed to search targets")
        return False

    print("\n✓ All ChEMBL tools working!")
    return True


def test_fda_tools():
    """Test FDA tools for drug labeling and safety data."""
    print("\n" + "="*80)
    print("PHASE 5: Testing FDA Tools (Drug Safety)")
    print("="*80)

    # Test 1: Get adverse reactions
    print("\n[Test 1] Get adverse reactions for metformin...")
    result = use_tools(
        "FDA_get_adverse_reactions_by_drug_name",
        drug_name="metformin"
    )

    # FDA label tools give `results` at the top level, without `data`.
    adverse = result["results"][0]["adverse_reactions"][0]
    print(f"✓ Adverse reactions: {adverse[:100]}...")

    # Test 2: Get active ingredients
    print("\n[Test 2] Get active ingredients for Lipitor...")
    result = use_tools(
        "FDA_get_active_ingredient_info_by_drug_name",
        drug_name="Lipitor"
    )

    active = result["results"][0]["active_ingredient"][0]
    print(f"✓ Active ingredient: {active}")

    print("\n✓ All FDA tools working!")
    return True


def test_integration_workflow():
    """Test complete workflow: GWAS → Gene → Druggability → Drug Discovery."""
    print("\n" + "="*80)
    print("PHASE 6: Testing Integrated Workflow")
    print("="*80)

    print("\n[WORKFLOW] Find druggable targets for Type 2 Diabetes:")
    print("-" * 80)

    # Step 1: Get GWAS associations
    print("\n1. Get top GWAS associations for T2D...")
    result = use_tools(
        "gwas_get_associations_for_trait",
        disease_trait="type 2 diabetes",
        size=10
    )

    if not result or 'data' not in result:
        print("✗ Workflow failed at step 1")
        return False

    genes = set()
    for assoc in result['data'][:10]:
        genes.update(assoc.get('mapped_genes', []))

    print(f"✓ Found {len(genes)} unique genes from GWAS")
    print(f"  Genes: {list(genes)[:10]}")

    # Step 2: Get target-disease associations
    print("\n2. Get target-disease associations for T2D...")
    result = use_tools(
        "OpenTargets_get_associated_targets_by_disease_efoId",
        efoId="MONDO_0005148"
    )

    if not result or 'data' not in result:
        print("✗ Workflow failed at step 2")
        return False

    targets = result['data'].get('disease', {}).get('associatedTargets', {}).get('rows', [])
    print(f"✓ Found {len(targets)} associated targets")

    # Find overlap
    target_genes = {t.get('target', {}).get('approvedSymbol') for t in targets[:50]}
    overlap = genes & target_genes
    print(f"  Overlap with GWAS genes: {len(overlap)} genes")
    print(f"  Overlapping: {list(overlap)[:5]}")

    # Step 3: Get existing drugs
    print("\n3. Get existing drugs for T2D...")
    result = use_tools(
        "OpenTargets_get_associated_drugs_by_disease_efoId",
        efoId="MONDO_0005148"
    )

    if not result or 'data' not in result:
        print("✗ Workflow failed at step 3")
        return False

    drugs = result['data'].get('disease', {}).get('drugAndClinicalCandidates', {}).get('rows', [])
    # Approved for this disease; drug.maximumClinicalStage would say for any disease
    approved_drugs = [d for d in drugs if d.get('maxClinicalStage') == 'APPROVAL']

    print(f"✓ Found {len(approved_drugs)} approved drugs")
    for drug_data in approved_drugs[:5]:
        drug = drug_data.get('drug', {})
        mechanisms = (drug.get('mechanismsOfAction') or {}).get('rows') or []
        symbols = sorted({t.get('approvedSymbol') for m in mechanisms for t in m.get('targets') or []})
        print(f"  - {drug.get('name')} → {', '.join(symbols)}")

    # Step 4: Check tractability for top gene
    if overlap:
        top_gene = list(overlap)[0]
        print(f"\n4. Check tractability for {top_gene}...")

        # Get Ensembl ID first
        result = use_tools(
            "OpenTargets_get_disease_id_description_by_name",
            diseaseName=top_gene
        )

        # Note: Would need gene search to get Ensembl ID
        print(f"  (Tractability check would require Ensembl ID lookup)")

    print("\n✓ Integrated workflow successful!")
    print("\nSummary:")
    print(f"  - GWAS genes: {len(genes)}")
    print(f"  - Associated targets: {len(targets)}")
    print(f"  - Gene overlap: {len(overlap)}")
    print(f"  - Approved drugs: {len(approved_drugs)}")

    return True


def run_all_tests():
    """Run all test phases."""
    print("\n" + "="*80)
    print("GWAS-TO-DRUG TARGET DISCOVERY SKILL - TOOL VALIDATION")
    print("Testing all tools before skill implementation")
    print("="*80)

    results = {
        "GWAS Tools": test_gwas_tools(),
        "Open Targets Genetics": test_opentargets_genetics_tools(),
        "Open Targets Platform": test_opentargets_platform_tools(),
        "ChEMBL Tools": test_chembl_tools(),
        "FDA Tools": test_fda_tools(),
        "Integration Workflow": test_integration_workflow(),
    }

    print("\n" + "="*80)
    print("TEST RESULTS SUMMARY")
    print("="*80)

    for phase, passed in results.items():
        status = "✓ PASS" if passed else "✗ FAIL"
        print(f"{status}: {phase}")

    all_pass = all(results.values())

    if all_pass:
        print("\n" + "="*80)
        print("✓ ALL TESTS PASSED - Ready to implement skill!")
        print("="*80)
    else:
        print("\n" + "="*80)
        print("✗ SOME TESTS FAILED - Fix issues before proceeding")
        print("="*80)

    return all_pass


if __name__ == "__main__":
    success = run_all_tests()
    exit(0 if success else 1)
