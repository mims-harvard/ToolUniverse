#!/usr/bin/env python3
"""
Precision Medicine Workflow

Professional precision medicine pipeline integrating genomics, drug response
prediction, and clinical trial matching for personalized treatment.
"""

from tooluniverse.tools import (
    gwas_get_associations_for_snp,
    OpenTargets_get_disease_id_description_by_name,
    OpenTargets_get_associated_targets_by_disease_efoId,
    FDA_get_drug_names_by_indication,
    OpenTargets_get_drug_chembId_by_generic_name,
    OpenTargets_get_drug_mechanisms_of_action_by_chemblId,
    search_clinical_trials,
    get_clinical_trial_eligibility_criteria,
)


def answer_data(answer):
    """The data of a tool answer. A tool reports an error as a value."""
    if answer.get("status") != "success":
        raise RuntimeError(answer.get("error"))
    return answer["data"]


def precision_medicine_workflow(patient_genotype: list, disease_name: str):
    """
    Precision medicine workflow integrating genomics, drug response, and clinical data.

    Args:
        patient_genotype: List of patient genetic variants (rs IDs)
        disease_name: Patient's disease condition

    Returns:
        dict: Structured results with variant associations, drug targets, and trial matches
    """
    print(f"=== Precision Medicine Workflow for {disease_name} ===")

    results = {
        "disease": disease_name,
        "variant_associations": {},
        "disease_targets": [],
        "candidate_drugs_with_target_overlap": [],
        "matching_trials": [],
    }

    # Step 1: Genomic analysis
    print(f"\n1. Analyzing patient genotype ({len(patient_genotype)} variants)...")
    for variant in patient_genotype[:3]:  # Analyze first 3 variants
        print(f"   Analyzing variant: {variant}")
        try:
            answer = gwas_get_associations_for_snp(rs_id=variant)
            assoc = answer_data(answer)
            total = answer["metadata"]["pagination"]["totalElements"]
            print(f"     Associations: {len(assoc)} read of {total}")
        except Exception as e:
            print(f"     Error: {e}")
            assoc = None
        results["variant_associations"][variant] = assoc

    # Step 2: Disease target analysis
    print("\n2. Analyzing disease targets...")
    disease_info = OpenTargets_get_disease_id_description_by_name(
        diseaseName=disease_name
    )

    if disease_info and 'data' in disease_info:
        hits = disease_info['data']['search']['hits']
        if hits:
            efo_id = hits[0]['id']
            print(f"   Disease EFO ID: {efo_id}")
            results["disease_efo"] = efo_id

            # Get associated targets
            targets = OpenTargets_get_associated_targets_by_disease_efoId(
                efoId=efo_id
            )

            if targets and 'data' in targets:
                target_data = targets['data']['disease']['associatedTargets']
                target_rows = target_data['rows']
                print(f"   Found {len(target_rows)} disease targets")
                
                # Store top targets
                for row in target_rows[:10]:
                    target_id = row.get("target", {}).get("id")
                    target_symbol = row.get("target", {}).get("approvedSymbol")
                    score = row.get("score")
                    results["disease_targets"].append({
                        "id": target_id,
                        "symbol": target_symbol,
                        "score": score,
                    })

    # Step 3: Drug response prediction
    print("\n3. Predicting drug response...")
    # Drugs whose FDA label names the disease, and the targets they act on
    fda = FDA_get_drug_names_by_indication(
        indication=disease_name, limit=5, skip=0
    )
    fda_names = []
    if isinstance(fda, dict) and fda.get("results"):
        for it in fda["results"]:
            if isinstance(it, dict):
                nm = it.get("openfda.generic_name")
                if nm and nm[0] not in fda_names:
                    fda_names.append(nm[0])
    
    print(f"   Found {len(fda_names)} drug names in FDA labels")
    
    # Calculate target overlap for each drug
    disease_syms = {t["symbol"] for t in results["disease_targets"]}
    for nm in fda_names[:3]:
        print(f"   Analyzing drug: {nm}")
        drug_targets = set()
        try:
            hits = answer_data(
                OpenTargets_get_drug_chembId_by_generic_name(drugName=nm)
            )["search"]["hits"]
            for hit in hits[:1]:
                drug = answer_data(
                    OpenTargets_get_drug_mechanisms_of_action_by_chemblId(
                        chemblId=hit["id"]
                    )
                )["drug"]
                for row in drug["mechanismsOfAction"]["rows"]:
                    drug_targets |= {t["approvedSymbol"] for t in row["targets"]}
        except Exception as e:
            print(f"     Error: {e}")
        print(f"     Targets: {', '.join(sorted(drug_targets)) or 'none found'}")
        
        overlap_count = len(disease_syms & drug_targets)
        results["candidate_drugs_with_target_overlap"].append({
            "drug": nm,
            "overlap_count": overlap_count,
            "drug_targets": list(drug_targets),
        })
        print(f"     Target overlap: {overlap_count}")

    # Step 4: Clinical trial matching
    print("\n4. Finding matching clinical trials...")
    try:
        trials = answer_data(search_clinical_trials(
            query_term="biomarker",
            condition=disease_name,
            pageSize=5
        ))
    except Exception as e:
        print(f"   Error: {e}")
        trials = None

    if trials:
        print(f"   Found {trials['total_count']} trials that name a biomarker")
        for tr in trials["studies"][:3]:
            nct = tr.get("NCT ID")
            if not nct:
                continue
            print(f"   Analyzing trial: {nct}")
            try:
                elig = answer_data(
                    get_clinical_trial_eligibility_criteria(nct_ids=[nct])
                )[0]["eligibility_criteria"]
                print(f"     Eligibility criteria: {len(elig)} characters")
            except Exception as e:
                print(f"     Error: {e}")
                elig = None
            results["matching_trials"].append({
                "nctId": nct,
                "title": tr.get("brief_title"),
                "eligibility": elig,
            })

    print("\n=== Precision Medicine Workflow Complete ===")
    return results


if __name__ == "__main__":
    # Example usage
    results = precision_medicine_workflow(
        patient_genotype=["rs1801133", "rs429358", "rs7412"],
        disease_name="Alzheimer's disease"
    )
    
    print(f"\nResults summary:")
    print(f"- Disease: {results['disease']}")
    print(f"- Variants analyzed: {len(results['variant_associations'])}")
    print(f"- Disease targets: {len(results['disease_targets'])}")
    print(f"- Candidate drugs: {len(results['candidate_drugs_with_target_overlap'])}")
    print(f"- Matching trials: {len(results['matching_trials'])}")

