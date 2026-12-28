#!/usr/bin/env python3
"""ProteinsPlus tools -- binding sites, structure quality, protonation, diagrams.

Every ProteinsPlus tool hands back the URLs of the result files the service
wrote, not parsed numbers: the pocket table, the quality CSVs, the protonated
PDB, the diagram images. Download a file to read the values out of it.
ProteinsPlus does not dock; for docking see SwissDock_dock_ligand or
NvidiaNIM_diffdock.
"""

from tooluniverse import ToolUniverse


def example_binding_site_prediction():
    """Example 1: Predict druggable binding sites in a protein structure."""
    print("=" * 80)
    print("Example 1: Binding Site Prediction (DoGSiteScorer)")
    print("=" * 80)

    tu = ToolUniverse()
    tu.load_tools()

    # Predict binding sites in hemoglobin (4HHB)
    result = tu.tools.ProteinsPlus_predict_binding_sites(pdb_id="4HHB", chain="A")

    if result.get("status") == "error":
        print(f"Error: {result['error']}")
    else:
        data = result["data"]
        # result_table is the pocket description table (volume, surface, drug
        # score per pocket); residues holds one PDB file per pocket.
        print(f"Pocket table: {data.get('result_table', 'N/A')}")
        print(f"Pocket residue files: {len(data.get('residues', []))}")
        for url in data.get("residues", [])[:3]:
            print(f"  - {url.rsplit('/', 1)[-1]}")

    tu.close()


def example_structure_validation():
    """Example 2: Check structure quality before docking."""
    print("\n" + "=" * 80)
    print("Example 2: Structure Quality Check (StructureProfiler)")
    print("=" * 80)

    tu = ToolUniverse()
    tu.load_tools()

    result = tu.tools.ProteinsPlus_profile_structure_quality(
        pdb_id="1A2B", setting="combined"
    )

    if result.get("status") == "error":
        print(f"Error: {result['error']}")
    else:
        data = result["data"]
        # One CSV per level: the complex, its active sites, its ligands.
        print(f"Complex report:     {data.get('complex', 'N/A')}")
        print(f"Active site report: {data.get('activesite', 'N/A')}")
        print(f"Ligand report:      {data.get('ligands', 'N/A')}")
        print("The geometry, clash and stereochemistry checks are in the CSVs.")

    tu.close()


def example_protonation():
    """Example 3: Add hydrogens before docking or scoring."""
    print("\n" + "=" * 80)
    print("Example 3: Protonation (ProtoSS)")
    print("=" * 80)

    tu = ToolUniverse()
    tu.load_tools()

    result = tu.tools.ProteinsPlus_protonate_structure(pdb_id="1A2B")

    if result.get("status") == "error":
        print(f"Error: {result['error']}")
    else:
        data = result["data"]
        print(f"Protonated protein: {data.get('protein', 'N/A')}")
        print(f"Protonated ligands: {data.get('ligands', 'N/A')}")
        print(f"ProtoSS log:        {data.get('log', 'N/A')}")

    tu.close()


def example_interaction_diagram():
    """Example 4: Draw the protein-ligand interactions of a complex."""
    print("\n" + "=" * 80)
    print("Example 4: Interaction Diagram (PoseView)")
    print("=" * 80)

    tu = ToolUniverse()
    tu.load_tools()

    # The ligand is named residue_chain_number, as it appears in the structure:
    # HEM_A_142 is the heme of chain A in 4HHB. A bare HET code is refused.
    result = tu.tools.ProteinsPlus_generate_interaction_diagram(
        pdb_id="4HHB", ligand="HEM_A_142"
    )

    if result.get("status") == "error":
        print(f"Error: {result['error']}")
        print("Check the ligand name against the structure's HET records.")
    else:
        data = result["data"]
        # The hydrogen bonds, hydrophobic contacts and pi-stacking are drawn in
        # the picture; the service returns no machine-readable interaction list.
        print(f"PNG: {data.get('result_png_picture', 'N/A')}")
        print(f"PDF: {data.get('result_pdf_picture', 'N/A')}")
        print(f"SVG: {data.get('result_svg_picture', 'N/A')}")

    tu.close()


def example_drug_discovery_workflow():
    """Example 5: Preparing a structure for docking."""
    print("\n" + "=" * 80)
    print("Example 5: Preparing a structure for docking")
    print("=" * 80)

    # use_cache is a per-call argument of tu.run, not a constructor one.
    tu = ToolUniverse()
    tu.load_tools()

    pdb_id = "1A2B"
    ligand_smiles = "CC(C)Cc1ccc(cc1)C(C)C(O)=O"  # Ibuprofen

    print(f"Target: PDB {pdb_id}")
    print("Ligand: Ibuprofen")

    # Step 1: Check structure quality
    print("\n[Step 1] Checking structure quality...")
    quality = tu.tools.ProteinsPlus_profile_structure_quality(pdb_id=pdb_id)
    if quality.get("status") != "error":
        print(f"  Report: {quality['data'].get('complex', 'N/A')}")

    # Step 2: Predict binding sites
    print("\n[Step 2] Predicting binding sites...")
    sites = tu.tools.ProteinsPlus_predict_binding_sites(pdb_id=pdb_id)
    if sites.get("status") != "error":
        pockets = sites["data"].get("residues", [])
        print(f"  {len(pockets)} pocket files; the scores are in the table:")
        print(f"  {sites['data'].get('result_table', 'N/A')}")
    else:
        print(f"  No answer: {sites.get('error')}")

    # Step 3: Add hydrogens
    print("\n[Step 3] Protonating...")
    protonated = tu.tools.ProteinsPlus_protonate_structure(pdb_id=pdb_id)
    if protonated.get("status") != "error":
        print(f"  Prepared structure: {protonated['data'].get('protein', 'N/A')}")

    # Step 4: Docking is a different tool
    print("\n[Step 4] Docking happens elsewhere:")
    print("  SwissDock_dock_ligand(pdb_id=..., ligand_smiles=...) runs as a task,")
    print("  and NvidiaNIM_diffdock(protein=..., ligand=...) takes file content.")

    # Step 5: ADMET properties of the ligand
    print("\n[Step 5] ADMET properties of the ligand...")
    admet = tu.tools.ADMETAI_predict_physicochemical_properties(smiles=ligand_smiles)
    if admet.get("status") == "error":
        # The ADMET models ship in the ml extra: pip install tooluniverse[ml]
        print(f"  Not available: {admet['error']}")
    else:
        for name, value in list((admet.get("data") or {}).items())[:5]:
            print(f"  {name}: {value}")

    print("\n[Workflow Complete]")
    tu.close()


if __name__ == "__main__":
    print("ProteinsPlus Tools - Structure-Based Drug Design Examples")
    print("=" * 80)
    print()

    try:
        example_binding_site_prediction()
        example_structure_validation()
        example_protonation()
        example_interaction_diagram()
        example_drug_discovery_workflow()
    except KeyboardInterrupt:
        print("\n\nInterrupted by user")
    except Exception as e:
        print(f"\n\nError: {e}")
        import traceback

        traceback.print_exc()

    print("\n" + "=" * 80)
    print("Examples complete!")
