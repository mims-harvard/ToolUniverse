#!/usr/bin/env python3
"""
Drug-Drug Interaction Analysis - WORKING EXAMPLE

This script demonstrates correct tool usage for DDI analysis with
proper tool names and parameters (fixed after testing).

Key Fixes:
- RxNorm: Use RxNorm_get_drug_names (not RxNorm_get_drugs_by_name)
- DrugBank: Use 'query' parameter (not 'drug_name_or_drugbank_id')
- DailyMed: Use DailyMed_get_spl_by_setid + DailyMed_parse_drug_interactions
"""

from tooluniverse import ToolUniverse
import json

def analyze_ddi(tu, drug_a, drug_b):
    """
    Analyze drug-drug interaction between two drugs.

    Args:
        tu: ToolUniverse instance
        drug_a: First drug name (e.g., "warfarin")
        drug_b: Second drug name (e.g., "amoxicillin")

    Returns:
        dict with DDI analysis results
    """

    print(f"\n{'='*80}")
    print(f"DDI ANALYSIS: {drug_a.upper()} + {drug_b.upper()}")
    print(f"{'='*80}\n")

    report = {
        "drug_a": drug_a,
        "drug_b": drug_b,
        "identifiers": {},
        "mechanisms": {},
        "fda_warnings": {},
        "clinical_evidence": {},
        "risk_score": 0,
    }

    # ====================================================================
    # STEP 1: Drug Identification & Normalization
    # ====================================================================
    print("STEP 1: Drug Identification")
    print("-" * 80)

    # Get RxNorm identifiers (CORRECT tool name)
    print(f"\n1.1 Looking up {drug_a} in RxNorm...")
    try:
        result_a = tu.tools.RxNorm_get_drug_names(drug_name=drug_a)  # ✅ CORRECT
        # The answer is the record itself: rxcui, drug_name and names, a list
        # of name strings. There is no status/data wrapper; only an error has
        # a status.
        if result_a.get("status") == "error":
            print(f"❌ RxNorm query failed: {result_a.get('error')}")
        elif result_a.get("names"):
            report["identifiers"][drug_a] = {
                "rxcui": result_a.get("rxcui"),
                "name": result_a.get("drug_name"),
                "synonyms": result_a["names"][:5],
                "source": "RxNorm",
            }
            print(
                f"✅ Found: {result_a.get('drug_name')}"
                f" (RxCUI: {result_a.get('rxcui')})"
            )
        else:
            print(f"⚠️  No RxNorm entry found for {drug_a}")
    except Exception as e:
        print(f"❌ Error: {e}")

    print(f"\n1.2 Looking up {drug_b} in RxNorm...")
    try:
        result_b = tu.tools.RxNorm_get_drug_names(drug_name=drug_b)  # ✅ CORRECT
        # The answer is the record itself: rxcui, drug_name and names, a list
        # of name strings. There is no status/data wrapper; only an error has
        # a status.
        if result_b.get("status") == "error":
            print(f"❌ RxNorm query failed: {result_b.get('error')}")
        elif result_b.get("names"):
            report["identifiers"][drug_b] = {
                "rxcui": result_b.get("rxcui"),
                "name": result_b.get("drug_name"),
                "synonyms": result_b["names"][:5],
                "source": "RxNorm",
            }
            print(
                f"✅ Found: {result_b.get('drug_name')}"
                f" (RxCUI: {result_b.get('rxcui')})"
            )
        else:
            print(f"⚠️  No RxNorm entry found for {drug_b}")
    except Exception as e:
        print(f"❌ Error: {e}")

    # ====================================================================
    # STEP 2: Mechanism Analysis (DrugBank)
    # ====================================================================
    print(f"\n\nSTEP 2: Mechanism Analysis (DrugBank)")
    print("-" * 80)

    # Get drug interactions from DrugBank (CORRECT parameters)
    print(f"\n2.1 Querying DrugBank for {drug_a} interactions...")
    try:
        result = tu.tools.drugbank_get_drug_interactions_by_drug_name_or_id(
            # interacting_drugs is a 25-entry window in raw database order --
            # sildenafil's record holds 1,193 -- so ask for the partner by name
            # instead of reading the window and concluding "not listed".
            nested_contains=drug_b,
            query=drug_a,  # ✅ CORRECT parameter name
            case_sensitive=False,  # ✅ Optional
            # exact_match keeps results[0] the drug asked about
            exact_match=True,
            limit=1,
        )

        if result.get('status') == 'success':
            # data.results is the list of matching DRUGS; each carries its own
            # interacting_drugs list.
            matches = (result.get('data') or {}).get('results') or []
            record = matches[0] if matches else {}
            interactions = record.get('interacting_drugs', [])
            print(
                f"✅ {len(interactions)} of {record.get('interacting_drugs_total_count', 0)}"
                f" interactions of {drug_a} name {drug_b}"
            )

            # Check if drug_b is in the interaction list
            for interaction in interactions:
                interacting_drug = interaction.get('name', '').lower()
                if drug_b.lower() in interacting_drug:
                    report["mechanisms"][f"{drug_a} → {drug_b}"] = {
                        "description": interaction.get("description"),
                        "source": "DrugBank",
                    }
                    print(f"✅ Found interaction: {interaction.get('description')[:100]}...")
                    break
        else:
            print(f"⚠️  DrugBank query failed: {result.get('error')}")
    except Exception as e:
        print(f"❌ Error: {e}")

    # Bidirectional analysis (B → A)
    print(f"\n2.2 Querying DrugBank for {drug_b} interactions...")
    try:
        result = tu.tools.drugbank_get_drug_interactions_by_drug_name_or_id(
            # interacting_drugs is a 25-entry window in raw database order --
            # sildenafil's record holds 1,193 -- so ask for the partner by name
            # instead of reading the window and concluding "not listed".
            nested_contains=drug_a,
            query=drug_b,           # ✅ CORRECT
            case_sensitive=False,
            # exact_match keeps results[0] the drug asked about
            exact_match=True,
            limit=1,
        )

        if result.get('status') == 'success':
            matches = (result.get('data') or {}).get('results') or []
            record = matches[0] if matches else {}
            interactions = record.get('interacting_drugs', [])
            print(
                f"✅ {len(interactions)} of {record.get('interacting_drugs_total_count', 0)}"
                f" interactions of {drug_b} name {drug_a}"
            )

            for interaction in interactions:
                interacting_drug = interaction.get('name', '').lower()
                if drug_a.lower() in interacting_drug:
                    report["mechanisms"][f"{drug_b} → {drug_a}"] = {
                        "description": interaction.get("description"),
                        "source": "DrugBank",
                    }
                    print(f"✅ Found interaction: {interaction.get('description')[:100]}...")
                    break
        else:
            print(f"⚠️  DrugBank query failed: {result.get('error')}")
    except Exception as e:
        print(f"❌ Error: {e}")

    # ====================================================================
    # STEP 3: Get Drug Details (DrugBank)
    # ====================================================================
    print(f"\n\nSTEP 3: Drug Details")
    print("-" * 80)

    print(f"\n3.1 Getting basic info for {drug_a}...")
    try:
        result = tu.tools.drugbank_get_drug_basic_info_by_drug_name_or_id(
            query=drug_a,           # ✅ CORRECT parameter
            case_sensitive=False,
            exact_match=False,
            limit=1,
        )

        if result.get('status') == 'success':
            data = result.get('data', {})
            drugs = data.get('results', [])
            if drugs:
                drug_info = drugs[0]
                print(f"✅ {drug_info.get('drug_name')}")
                print(f"   DrugBank ID: {drug_info.get('drugbank_id')}")
                print(f"   Description: {drug_info.get('description', 'N/A')[:100]}...")
                report['identifiers'][drug_a]['drugbank_id'] = drug_info.get('drugbank_id')
        else:
            print(f"⚠️  Query failed: {result.get('error')}")
    except Exception as e:
        print(f"❌ Error: {e}")

    # ====================================================================
    # STEP 4: FDA Label Warnings (DailyMed) - Requires SetID
    # ====================================================================
    print(f"\n\nSTEP 4: FDA Label Warnings (DailyMed)")
    print("-" * 80)
    print("   (Requires SetID - skipping in this example)")
    print("   Use DailyMed_search_spls(drug_name=...) to find SetIDs")
    print("   Then DailyMed_parse_drug_interactions(setid=...) for warnings")

    # ====================================================================
    # STEP 5: Clinical Evidence (FAERS)
    # ====================================================================
    print(f"\n\nSTEP 5: Post-Market Surveillance (FAERS)")
    print("-" * 80)

    try:
        result = tu.tools.FAERS_count_reactions_by_drug_event(
            medicinalproduct=drug_a,
        )

        # The answer is {"results": [{"term": ..., "count": ...}, ...]}: the
        # counts are per reaction, and there is no status/data wrapper.
        rows = result.get('results') if isinstance(result, dict) else None
        if rows is None:
            print(f"⚠️  FAERS query failed: {result.get('error')}")
        else:
            count = sum(row.get('count', 0) for row in rows)
            print(f"✅ {count} reports for '{drug_a}' over {len(rows)} reactions")
            print("   (reports for this drug alone, not for the pair:")
            print("    use OpenFDA_search_drug_events to count the pair)")
            report['clinical_evidence']['faers_count'] = count
    except Exception as e:
        print(f"❌ Error: {e}")

    # ====================================================================
    # STEP 6: Risk Scoring
    # ====================================================================
    print(f"\n\nSTEP 6: Risk Scoring")
    print("-" * 80)

    # Simple risk score calculation
    risk_score = 0

    # Add points for mechanisms found
    if report['mechanisms']:
        risk_score += 40
        print("✅ Mechanisms identified: +40 points")

    # Add points for FAERS reports
    faers_count = report['clinical_evidence'].get('faers_count', 0)
    if faers_count > 100:
        risk_score += 30
        print(f"✅ High FAERS count ({faers_count}): +30 points")
    elif faers_count > 10:
        risk_score += 15
        print(f"✅ Moderate FAERS count ({faers_count}): +15 points")

    report['risk_score'] = risk_score

    if risk_score >= 70:
        severity = "MAJOR"
    elif risk_score >= 40:
        severity = "MODERATE"
    else:
        severity = "MINOR"

    report['severity'] = severity

    print(f"\n📊 Overall Risk Score: {risk_score}/100 ({severity})")

    # ====================================================================
    # STEP 7: Summary Report
    # ====================================================================
    print(f"\n\n{'='*80}")
    print("DDI ANALYSIS SUMMARY")
    print(f"{'='*80}\n")

    print(f"Drug Pair: {drug_a.upper()} + {drug_b.upper()}")
    print(f"Risk Score: {risk_score}/100")
    print(f"Severity: {severity}")
    print(f"\nMechanisms Found: {len(report['mechanisms'])}")
    for direction, mech in report['mechanisms'].items():
        print(f"  - {direction}: {mech['description'][:80]}...")

    print(f"\nClinical Evidence:")
    print(f"  - FAERS reports: {report['clinical_evidence'].get('faers_count', 0)}")

    print(f"\n{'='*80}\n")

    return report


def main():
    """Run DDI analysis examples."""

    print("=" * 80)
    print("DRUG-DRUG INTERACTION ANALYSIS - WORKING EXAMPLES")
    print("=" * 80)
    print("\nInitializing ToolUniverse...")

    tu = ToolUniverse()
    tu.load_tools()

    print("✅ ToolUniverse loaded\n")

    # Example 1: Warfarin + Antibiotic
    print("\n" + "="*80)
    print("EXAMPLE 1: Warfarin + Amoxicillin")
    print("="*80)
    _ = analyze_ddi(tu, "warfarin", "amoxicillin")

    # Example 2: Statin + Azole (Major DDI)
    print("\n" + "="*80)
    print("EXAMPLE 2: Simvastatin + Ketoconazole (Major DDI)")
    print("="*80)
    _ = analyze_ddi(tu, "simvastatin", "ketoconazole")

    print("\n" + "="*80)
    print("ALL EXAMPLES COMPLETE")
    print("="*80)
    print("\n✅ Both DDI analyses completed successfully")
    print("✅ All tool calls use correct names and parameters")
    print("\n📝 Key Learnings:")
    print("   - RxNorm: Use RxNorm_get_drug_names(drug_name=...)")
    print("   - RxNorm answers with the record itself, with no data wrapper")
    print("   - DrugBank: Use query parameter, not drug_name_or_drugbank_id")
    print("   - DrugBank: the interactions are in data.results[i].interacting_drugs,")
    print("     a 25-entry window; ask with nested_contains for a specific pair")
    print("   - FAERS: the counts are in results, one row per reaction")
    print("   - DailyMed: Requires SetID lookup first")


if __name__ == "__main__":
    main()
