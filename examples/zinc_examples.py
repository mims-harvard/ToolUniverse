"""
Example usage of the ZINC compound library tools.

ZINC is a free database of commercially available compounds for virtual
screening, maintained by the Irwin and Shoichet labs at UCSF. Lookups by ZINC
ID go to CartBlanche22 (cartblanche22.docking.org); the structure search goes
to SmallWorld (sw.docking.org), the graph-search service run beside ZINC, which
CartBlanche's own pages link to.

No authentication required.

Two searches ZINC does not offer are included at the end, because the tools
exist and answer with an error that says so: there is no search by compound
name and no search by property range.
"""

from tooluniverse import ToolUniverse

ASPIRIN_SMILES = "CC(=O)Oc1ccccc1C(=O)O"
ASPIRIN_ZINC_ID = "ZINC000000000053"


def main():
    tu = ToolUniverse()
    tu.load_tools()

    def run(name, arguments):
        return tu.run_one_function({"name": name, "arguments": arguments})

    print("=" * 60)
    print("ZINC Virtual Screening Library Tools Examples")
    print("=" * 60)

    # Example 1: a compound by its ZINC ID
    print("\n1. Get a compound by ZINC ID")
    result = run(
        "ZINC_get_compound",
        {"operation": "get_compound", "zinc_id": ASPIRIN_ZINC_ID},
    )
    if result.get("status") == "success":
        data = result["data"]
        print(f"   ZINC ID: {data.get('zinc_id')}")
        print(f"   SMILES:  {data.get('smiles')}")
        print(f"   Formula: {data.get('formula')}")
        print(f"   MW:      {data.get('mwt')}")
        print(f"   LogP:    {data.get('logp')}")
        print(f"   Catalogs offering it: {data.get('n_catalogs')}")
    else:
        print(f"   Error: {result.get('error')}")

    # Example 2: who sells it, and at what price
    print("\n2. Where that compound can be bought")
    result = run(
        "ZINC_get_purchasable",
        {"operation": "get_purchasable", "zinc_id": ASPIRIN_ZINC_ID},
    )
    if result.get("status") == "success":
        data = result["data"]
        print(f"   Vendors: {data.get('vendor_count')}")
        for vendor in (data.get("vendors") or [])[:5]:
            price = vendor.get("price")
            amount = f"{price} for {vendor.get('quantity')} {vendor.get('unit')}"
            print(
                f"   - {vendor.get('catalog_name')} "
                f"({vendor.get('supplier_code')}): "
                f"{amount if price is not None else 'no price listed'}"
            )
    else:
        print(f"   Error: {result.get('error')}")

    # Example 3: the structure itself, and its near neighbours
    print("\n3. Structure search: the compound and its neighbours")
    result = run(
        "ZINC_search_by_smiles",
        {
            "operation": "search_by_smiles",
            "smiles": ASPIRIN_SMILES,
            # 0 is the same molecular graph; raise it for analogues further
            # away. SmallWorld lists the near neighbours of a dist-0 query
            # too, so read each hit's own distance.
            "dist": 0,
            "database": "in-stock",
            "count": 5,
        },
    )
    if result.get("status") == "success":
        print(
            f"   Database searched: {result.get('database')} "
            f"({result.get('database_entries'):,} compounds)"
        )
        print(
            f"   Hits found: {result.get('hits_found')}, "
            f"returned: {result.get('count')}, "
            f"exact: {result.get('exact_matches')}"
        )
        if not result.get("search_complete"):
            # A search the server ended early still returns the hits it had.
            print(f"   Note: {result.get('note')}")
        for hit in result["data"]:
            print(
                f"   - {hit.get('zinc_id')}  {hit.get('smiles')}  "
                f"distance {hit.get('distance')} ({hit.get('match')}), "
                f"ECFP4 {hit.get('ecfp4_similarity')}"
            )
    else:
        print(f"   Error: {result.get('error')}")

    # Example 4: a wider search, for analogues rather than the compound
    print("\n4. Analogues up to two graph edits away")
    result = run(
        "ZINC_search_by_smiles",
        {
            "operation": "search_by_smiles",
            "smiles": ASPIRIN_SMILES,
            "dist": 2,
            "database": "interesting",
            "count": 5,
        },
    )
    if result.get("status") == "success":
        analogues = [hit for hit in result["data"] if hit.get("distance")]
        print(f"   {len(analogues)} analogue(s) among {result.get('count')} hits:")
        for hit in analogues:
            print(
                f"   - {hit.get('zinc_id')}  {hit.get('smiles')}  "
                f"distance {hit.get('distance')}"
            )
    else:
        print(f"   Error: {result.get('error')}")

    # Examples 5 and 6: the two searches ZINC does not offer. Both answer with
    # an error naming what to use instead, which is the answer to show here.
    print("\n5. Search by compound name (not offered by the service)")
    result = run(
        "ZINC_search_compounds",
        {"operation": "search_compounds", "query": "aspirin"},
    )
    print(f"   {result.get('status')}: {result.get('error')}")

    print("\n6. Search by property range (not offered by the service)")
    result = run(
        "ZINC_search_by_properties",
        {"operation": "search_by_properties", "mwt_min": 150, "mwt_max": 200},
    )
    print(f"   {result.get('status')}: {result.get('error')}")


if __name__ == "__main__":
    main()
