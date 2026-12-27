"""
Example usage of HMDB (Human Metabolome Database) tools.

The tools take HMDB identifiers and names. HMDB itself offers no open API, so the
answers come from PubChem (compound data) and CTD (disease associations), which
is what `metadata.source` says.

No authentication required for basic access.
"""

from tooluniverse import ToolUniverse


def main():
    # Initialize ToolUniverse
    tu = ToolUniverse()
    tu.load_tools()

    print("=" * 60)
    print("HMDB (Human Metabolome Database) Tools Examples")
    print("=" * 60)

    # Example 1: Get metabolite by HMDB ID
    print("\n1. Get metabolite by HMDB ID (1-Methylhistidine)")
    result = tu.run(
        {
            "name": "HMDB_get_metabolite",
            "arguments": {"operation": "get_info", "hmdb_id": "HMDB0000001"},
        }
    )
    if result.get("status") == "success":
        data = result["data"]
        print(f"   Name: {data.get('name')}")
        print(f"   Formula: {data.get('formula')}")
        print(f"   MW: {data.get('molecular_weight')}")
        print(f"   SMILES: {data.get('smiles')}")
        print(f"   Source: {result['metadata']['source']}")
    else:
        print(f"   Error: {result.get('error')}")

    # Example 2: Search for metabolites
    print("\n2. Search for glucose metabolites")
    result = tu.run(
        {
            "name": "HMDB_search",
            "arguments": {"operation": "search", "query": "glucose"},
        }
    )
    if result.get("status") == "success":
        data = result["data"]
        print(f"   Query: {data.get('query')}")
        print(f"   Results found: {data.get('count', 0)}")
        if data.get("results"):
            for r in data["results"][:3]:
                print(f"   - {r['name']}, {r['formula']}, CID {r['pubchem_cid']}")
    else:
        print(f"   Error: {result.get('error')}")

    # Example 3: Get disease associations
    print("\n3. Get disease associations for phenylalanine (HMDB0000159)")
    result = tu.run(
        {
            "name": "HMDB_get_diseases",
            "arguments": {"operation": "get_diseases", "hmdb_id": "HMDB0000159"},
        }
    )
    if result.get("status") == "success":
        data = result["data"]
        print(f"   Metabolite: {data.get('compound_name')}")
        print(f"   Diseases: {data.get('disease_count', 0)}")
        if data.get("diseases"):
            print("   Disease associations:")
            for d in data["diseases"][:5]:
                evidence = d.get("direct_evidence") or "inferred"
                print(f"   - {d['disease_name']} ({d['disease_id']}, {evidence})")
    else:
        print(f"   Error: {result.get('error')}")

    # Example 4: Get lactate info (common metabolic biomarker)
    print("\n4. Get lactate information (HMDB0000190)")
    result = tu.run(
        {
            "name": "HMDB_get_metabolite",
            "arguments": {"operation": "get_info", "hmdb_id": "HMDB0000190"},
        }
    )
    if result.get("status") == "success":
        data = result["data"]
        print(f"   Name: {data.get('name')}")
        print(f"   IUPAC name: {data.get('iupac_name')}")
        print(f"   Formula: {data.get('formula')}")
        print(f"   InChIKey: {data.get('inchikey')}")
    else:
        print(f"   Error: {result.get('error')}")


if __name__ == "__main__":
    main()
