"""
Examples for using BindingDB tools in ToolUniverse.

BindingDB is a public database of measured binding affinities
containing 3.2M measurements for 1.4M compounds and 11.4K targets.

No authentication required.
"""

from tooluniverse import ToolUniverse


def main():
    tu = ToolUniverse()
    tu.load_tools()

    print("=" * 60)
    print("BindingDB (Protein-Ligand Binding) Examples")
    print("=" * 60)

    # Example 1: Get ligands for EGFR by UniProt
    print("\n1. Get EGFR ligands (P00533) with IC50 < 1000 nM:")
    print("-" * 40)
    result = tu.tools.BindingDB_get_ligands_by_uniprot(
        uniprot_id="P00533", affinity_cutoff=1000, limit=3
    )

    if result["status"] == "success":
        # The measurements are in data.affinities; total_affinities is how many
        # BindingDB holds, and has_more/next_offset page through them.
        data = result["data"]
        print(f"UniProt: {', '.join(data['uniprots'])}")
        print(f"Measurements: {data['returned']} of {data['total_affinities']}")
        for lig in data["affinities"]:
            print(
                f"  - ID: {lig.get('monomerid', 'N/A')},"
                f" {lig.get('affinity_type')} {lig.get('affinity')} nM,"
                f" SMILES: {lig.get('smile', 'N/A')[:30]}..."
            )
    else:
        print(f"Error: {result['error']}")

    # Example 2: Get ligands by PDB structure
    print("\n2. Get ligands for PDB 1M17 (EGFR structure):")
    print("-" * 40)
    result = tu.tools.BindingDB_get_ligands_by_pdb(
        pdb_ids="1M17", affinity_cutoff=100, limit=3
    )

    if result["status"] == "success":
        data = result["data"]
        print(f"PDB IDs: {', '.join(data['pdbs'])}")
        print(f"Measurements: {data['returned']} of {data['total_affinities']}")
    else:
        print(f"Error: {result['error']}")

    # Example 3: Search by target
    # BindingDB's API takes a UniProt accession, not a protein or gene name:
    # P35354 is COX-2 (prostaglandin G/H synthase 2).
    print("\n3. Search for COX-2 (P35354) inhibitors:")
    print("-" * 40)
    result = tu.tools.BindingDB_search_by_target(query="P35354", limit=3)

    if result["status"] == "success":
        data = result["data"]
        print(f"Target: {data['affinities'][0]['query'] if data['affinities'] else 'none'}")
        print(f"Measurements: {data['returned']} of {data['total_affinities']}")
    else:
        print(f"Error: {result['error']}")


if __name__ == "__main__":
    main()
