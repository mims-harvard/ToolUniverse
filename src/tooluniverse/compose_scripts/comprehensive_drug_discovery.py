"""
Comprehensive Drug Discovery Pipeline
Complete end-to-end drug discovery workflow from disease to optimized candidates
"""

from tooluniverse.compose_scripts import payload


def _tool_error(result, tool_name):
    """The inner tool's own diagnosis, never a bare exception text.

    An inner tool reports a failure as a value (`{"status": "error",
    "error": ...}`) or, when it is not loaded, as the string "Invalid function
    call: ...". Reading the success shape off either one produced a KeyError
    whose text ("'data'") told the caller nothing.
    """
    if isinstance(result, dict):
        for key in ("error", "message", "result"):
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                return f"{tool_name}: {value}"
    if isinstance(result, str) and result.strip():
        return f"{tool_name}: {result}"
    return f"{tool_name}: returned no usable answer ({type(result).__name__})"


def compose(arguments, tooluniverse, call_tool):
    """End-to-end drug discovery: Target → Lead → Optimization → Validation"""

    disease_efo_id = arguments["disease_efo_id"]
    results = {}

    # Phase 1: Target Identification & Validation
    print("Phase 1: Target Identification...")
    target_result = call_tool(
        "OpenTargets_get_associated_targets_by_disease_efoId",
        {"efoId": disease_efo_id},
    )
    target_data = payload(target_result)
    # A tool that is not loaded answers with a text, and "disease" is in its name.
    if not isinstance(target_data, dict) or "disease" not in target_data:
        # `target_result["data"]` on an error envelope raised KeyError and the
        # pipeline reported `{"error": "'data'"}` -- while the tool itself had
        # said exactly what was wrong: OpenTargets migrated its disease ids
        # from EFO to MONDO, so EFO_0000305 (the shipped example) now resolves
        # to null. Carry the tool's own message instead of the KeyError.
        results["target_selection"] = {
            "error": _tool_error(
                target_result,
                "OpenTargets_get_associated_targets_by_disease_efoId",
            ),
            "disease_efo_id": disease_efo_id,
        }
        return results
    associated = (target_data.get("disease") or {}).get("associatedTargets") or {}
    selected_targets = (associated.get("rows") or [])[:5]
    results["target_selection"] = target_result
    results["targets_considered"] = [
        {
            "id": (row.get("target") or {}).get("id"),
            "symbol": (row.get("target") or {}).get("approvedSymbol"),
            "score": row.get("score"),
        }
        for row in selected_targets
        if isinstance(row, dict)
    ]
    print(f"✅ Found {len(selected_targets)} targets")

    # Phase 2: Lead Compound Discovery (using OpenTargets drugs)
    print("Phase 2: Lead Discovery...")
    # No `size`: the tool declares no such parameter and openTargets answers
    # with the whole list either way (1,032 rows for breast cancer).
    known_drugs = call_tool(
        "OpenTargets_get_associated_drugs_by_disease_efoId",
        {"efoId": disease_efo_id},
    )
    drugs_payload = payload(known_drugs)
    drugs_answered = isinstance(drugs_payload, dict) and "disease" in drugs_payload
    disease_block = (drugs_payload.get("disease") if drugs_answered else None) or {}
    # OpenTargets renamed this block: it answers `drugAndClinicalCandidates`
    # today and the script only read `knownDrugs`, so every disease -- including
    # one with 20 rows upstream -- was reported as "No drug data available".
    # Both names are read, newest first.
    drugs_data = (
        disease_block.get("drugAndClinicalCandidates")
        or disease_block.get("knownDrugs")
        or {}
    )
    drug_rows = drugs_data.get("rows") or []
    if drug_rows:
        results["lead_discovery"] = {
            "total_drugs": len(drug_rows),
            "total_drugs_upstream": drugs_data.get("count"),
            # OpenTargets reports a clinical STAGE, not an `isApproved` flag --
            # that key is in neither the query nor the return schema, so the
            # count of approved drugs was 0 beside a list of 1,032 of them.
            # `maxClinicalStage` is the stage reached for THIS disease;
            # `drug.maximumClinicalStage` the highest for any indication, so
            # the two are counted apart rather than merged.
            "approved_for_this_disease": sum(
                row.get("maxClinicalStage") == "APPROVAL" for row in drug_rows
            ),
            "approved_for_any_indication": sum(
                (row.get("drug") or {}).get("maximumClinicalStage") == "APPROVAL"
                for row in drug_rows
            ),
            "drug_data": drug_rows,  # Store full drug data for safety assessment
        }
        print(f"✅ Found {len(drug_rows)} known drugs")
    else:
        results["lead_discovery"] = {
            "error": _tool_error(
                known_drugs, "OpenTargets_get_associated_drugs_by_disease_efoId"
            )
            if not drugs_answered
            else "OpenTargets lists no drugs or clinical candidates for this disease"
        }
        print("⚠️ No drug data available")

    # Phase 3: Safety Assessment (using ADMETAI tools)
    print("Phase 3: Safety Assessment...")
    safety_assessments = []

    # Extract SMILES from known drugs for ADMET assessment
    try:
        if "lead_discovery" in results and "total_drugs" in results["lead_discovery"]:
            # Get drug SMILES from OpenTargets drug data
            drug_data = results["lead_discovery"].get("drug_data", [])
            if drug_data:
                # Extract SMILES from first few drugs for assessment
                test_smiles = []
                processed_drugs = set()  # Track processed drugs to avoid duplicates

                for drug in drug_data[:5]:  # Test first 5 drugs
                    if "drug" in drug:
                        drug_info = drug["drug"]
                        drug_name = drug_info.get("name", "")

                        # Skip if already processed
                        if drug_name in processed_drugs:
                            continue
                        processed_drugs.add(drug_name)

                        # Try to get SMILES from drug name using PubChem
                        if drug_name:
                            try:
                                # Get CID from drug name
                                cid_result = payload(
                                    call_tool(
                                        "PubChem_get_CID_by_compound_name",
                                        {"name": drug_name},
                                    )
                                )

                                if (
                                    cid_result
                                    and "IdentifierList" in cid_result
                                    and "CID" in cid_result["IdentifierList"]
                                ):
                                    cids = cid_result["IdentifierList"]["CID"]
                                    if cids:
                                        # Get SMILES from first CID
                                        smiles_result = payload(
                                            call_tool(
                                                "PubChem_get_compound_properties_by_CID",
                                                {"cid": cids[0]},
                                            )
                                        )

                                        if (
                                            smiles_result
                                            and "PropertyTable" in smiles_result
                                        ):
                                            properties = smiles_result[
                                                "PropertyTable"
                                            ].get("Properties", [])
                                            if properties:
                                                # Try CanonicalSMILES first, then ConnectivitySMILES
                                                smiles = properties[0].get(
                                                    "CanonicalSMILES"
                                                ) or properties[0].get(
                                                    "ConnectivitySMILES"
                                                )
                                                if (
                                                    smiles and smiles not in test_smiles
                                                ):  # Avoid duplicate SMILES
                                                    test_smiles.append(smiles)
                                                    print(
                                                        f"✅ Found SMILES for {drug_name}: {smiles[:50]}..."
                                                    )

                                                    # Stop after finding 3 unique SMILES
                                                    if len(test_smiles) >= 3:
                                                        break
                            except Exception as e:
                                print(f"⚠️ Failed to get SMILES for {drug_name}: {e}")

                if test_smiles:
                    # Test BBB penetrance
                    bbb_result = call_tool(
                        "ADMETAI_predict_BBB_penetrance", {"smiles": test_smiles}
                    )

                    # Test bioavailability
                    bio_result = call_tool(
                        "ADMETAI_predict_bioavailability", {"smiles": test_smiles}
                    )

                    # Test toxicity
                    tox_result = call_tool(
                        "ADMETAI_predict_toxicity", {"smiles": test_smiles}
                    )

                    safety_assessments.append(
                        {
                            "compounds_assessed": len(test_smiles),
                            "bbb_penetrance": bbb_result,
                            "bioavailability": bio_result,
                            "toxicity": tox_result,
                        }
                    )

                    results["safety_assessment"] = safety_assessments
                    print(
                        f"✅ Completed safety assessment for {len(test_smiles)} compounds"
                    )
                else:
                    print("⚠️ No SMILES data available for safety assessment")
                    results["safety_assessment"] = {"error": "No SMILES data available"}
            else:
                print("⚠️ No drug data available for safety assessment")
                results["safety_assessment"] = {"error": "No drug data available"}
        else:
            print("⚠️ Lead discovery phase failed, skipping safety assessment")
            results["safety_assessment"] = {"error": "Lead discovery phase failed"}
    except Exception as e:
        print(f"⚠️ Safety assessment failed: {e}")
        results["safety_assessment"] = {"error": str(e)}

    # Phase 4: Literature Validation
    print("Phase 4: Literature Validation...")
    try:
        literature_validation = call_tool(
            "LiteratureSearchTool",
            {"research_topic": f"drug discovery {disease_efo_id} therapeutic targets"},
        )
        results["literature_validation"] = literature_validation
        print("✅ Literature validation completed")
    except Exception as e:
        print(f"⚠️ Literature validation failed: {e}")
        results["literature_validation"] = {"error": str(e)}

    return results
