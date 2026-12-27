"""
Example usage of ZINC compound library tools.

ZINC is a free database of commercially available compounds for
virtual screening, containing 750M+ purchasable molecules.

No authentication required.
"""

from tooluniverse import ToolUniverse


def main():
    # Initialize ToolUniverse
    tu = ToolUniverse()
    tu.load_tools()

    print("=" * 60)
    print("ZINC Virtual Screening Library Tools Examples")
    print("=" * 60)

    # Example 1: Get a compound by ZINC ID (aspirin)
    print("\n1. Get compound by ZINC ID")
    result = tu.run(
        {
            "name": "ZINC_get_compound",
            "arguments": {"zinc_id": "ZINC000000000053"},
        }
    )
    if result.get("status") == "success":
        data = result["data"]
        print(f"   ZINC ID: {data.get('zinc_id')}")
        print(f"   SMILES: {data.get('smiles')}")
        print(f"   MW: {data.get('mwt')}")
        print(f"   LogP: {data.get('logp')}")
        print(f"   Catalogs: {data.get('n_catalogs')}")
    else:
        print(f"   Error: {result.get('error')}")

    # Example 2: Who sells it, and for how much
    print("\n2. Vendors for the same compound")
    result = tu.run(
        {
            "name": "ZINC_get_purchasable",
            "arguments": {"zinc_id": "ZINC000000000053"},
        }
    )
    if result.get("status") == "success":
        data = result["data"]
        print(f"   Vendors: {data.get('vendor_count')}")
        for vendor in data.get("vendors", [])[:5]:
            print(
                f"   - {vendor.get('catalog_name')}:"
                f" {vendor.get('price')} for"
                f" {vendor.get('quantity')} {vendor.get('unit')}"
            )
    else:
        print(f"   Error: {result.get('error')}")

    # Example 3: Structure search by SMILES
    # dist is the graph-edit distance: 0 is an exact match, larger is looser.
    print("\n3. Find compounds near aspirin")
    aspirin_smiles = "CC(=O)Oc1ccccc1C(=O)O"
    result = tu.run(
        {
            "name": "ZINC_search_by_smiles",
            "arguments": {
                "smiles": aspirin_smiles,
                "dist": 4,
                "count": 10,
            },
        }
    )
    if result.get("status") == "success":
        # The hits are the data list itself, with count beside it.
        hits = result.get("data") or []
        print(f"   Query SMILES: {result.get('query_smiles')}")
        print(f"   Hits: {result.get('count', len(hits))}")
        for hit in hits[:5]:
            print(f"   - {hit.get('zinc_id')}: {hit.get('smiles')}")
        if not hits:
            print("   (ZINC22 holds no compound within this distance)")
    else:
        print(f"   Error: {result.get('error')}")

    # CartBlanche22, which serves ZINC22, offers no search by compound name and
    # no search by property range: ZINC_search_compounds and
    # ZINC_search_by_properties answer with an error that says so. Search by
    # structure, as above, or look a compound up by its ZINC ID.


if __name__ == "__main__":
    main()
