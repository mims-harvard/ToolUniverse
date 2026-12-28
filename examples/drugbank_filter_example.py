from tooluniverse import ToolUniverse
from typing import Any, Dict, List
import json

# Initialize tool universe
tooluni = ToolUniverse()
tooluni.load_tools()

print("=== DrugBank Vocabulary Filter Usage Examples ===\n")

# drugbank_vocab_filter filters the DrugBank vocabulary on ONE field at a time:
# field (which column), condition (contains, starts_with, ends_with, exact,
# not_empty) and value. Combine fields by filtering on the more selective one
# and checking the rest of each record yourself, as Example 4 below does.
filter_examples: List[Dict[str, Any]] = [
    {
        "name": "Example 1: Find all insulin-related drugs",
        "query": {
            "name": "drugbank_vocab_filter",
            "arguments": {
                "field": "Common name",
                "condition": "contains",
                "value": "insulin",
                "limit": 5,
            },
        },
    },
    {
        "name": "Example 2: Find drugs with a specific DrugBank ID pattern",
        "query": {
            "name": "drugbank_vocab_filter",
            "arguments": {
                "field": "DrugBank ID",
                "condition": "starts_with",
                "value": "DB001",
                "limit": 5,
            },
        },
    },
    {
        "name": "Example 3: Find drugs that carry a CAS number (quality check)",
        "query": {
            "name": "drugbank_vocab_filter",
            "arguments": {"field": "CAS", "condition": "not_empty", "limit": 3},
        },
    },
    {
        "name": "Example 4: Interferon drugs -- then keep the ones with a UNII",
        "query": {
            "name": "drugbank_vocab_filter",
            "arguments": {
                "field": "Common name",
                "condition": "contains",
                "value": "interferon",
                "limit": 10,
            },
        },
        "keep": lambda record: bool(record.get("UNII")),
    },
    {
        "name": "Example 5: Find drugs whose name ends with 'acid'",
        "query": {
            "name": "drugbank_vocab_filter",
            "arguments": {
                "field": "Common name",
                "condition": "ends_with",
                "value": "acid",
                "limit": 4,
            },
        },
    },
    {
        "name": "Example 6: Search the synonyms instead of the name",
        "query": {
            "name": "drugbank_vocab_filter",
            "arguments": {
                "field": "Synonyms",
                "condition": "contains",
                "value": "aspirin",
                "limit": 3,
            },
        },
    },
    {
        "name": "Example 7: Exact drug name match",
        "query": {
            "name": "drugbank_vocab_filter",
            "arguments": {
                "field": "Common name",
                "condition": "exact",
                "value": "Lepirudin",
                "limit": 5,
            },
        },
    },
    {
        "name": "Example 8: DB00 ids -- then keep the 'alfa' products with a CAS",
        "query": {
            "name": "drugbank_vocab_filter",
            "arguments": {
                "field": "DrugBank ID",
                "condition": "starts_with",
                "value": "DB00",
                "limit": 100,
            },
        },
        "keep": lambda record: "alfa" in (record.get("Common name") or "").lower()
        and bool(record.get("CAS")),
    },
]

for idx, example in enumerate(filter_examples, 1):
    print(f"[{idx}] {example['name']}")
    print("Filter Arguments:")
    print(json.dumps(example["query"]["arguments"], indent=2, ensure_ascii=False))

    try:
        result = tooluni.run(example["query"])

        if isinstance(result, dict) and "results" in result:
            total = result.get("total_matches", 0)
            returned = result.get("returned_results", 0)
            print(f"✅ Success: Found {total} matches, showing {returned} results")

            # Show first result details
            if result["results"]:
                first = result["results"][0]
                print(
                    f"   First result: {first.get('Common name', 'N/A')} (ID: {first.get('DrugBank ID', 'N/A')})"
                )
                if first.get("CAS"):
                    print(f"   CAS: {first['CAS']}")
                if first.get("UNII"):
                    print(f"   UNII: {first['UNII']}")
                if first.get("Synonyms"):
                    synonyms = (
                        first["Synonyms"][:100] + "..."
                        if len(first["Synonyms"]) > 100
                        else first["Synonyms"]
                    )
                    print(f"   Synonyms: {synonyms}")

            # Narrow further in Python where one field is not enough
            keep = example.get("keep")
            if keep:
                kept = [record for record in result["results"] if keep(record)]
                print(f"   Of those, {len(kept)} also match the second condition")
                for record in kept[:3]:
                    print(f"   - {record.get('Common name', 'N/A')}")

        elif isinstance(result, dict) and "error" in result:
            print(f"❌ Error: {result['error']}")
        else:
            print("❌ Unexpected result format")

    except Exception as e:
        print(f"❌ Exception: {e}")

    print("-" * 80)

print("\n=== Filter Usage Summary ===")
print(
    """
One call filters one field, with field, condition and value:

1. Contains (the default condition):
   {"field": "Common name", "condition": "contains", "value": "insulin"}

2. Starts with:
   {"field": "DrugBank ID", "condition": "starts_with", "value": "DB001"}

3. Ends with:
   {"field": "Common name", "condition": "ends_with", "value": "acid"}

4. Exact match:
   {"field": "Common name", "condition": "exact", "value": "Lepirudin"}

5. Data quality check (value is not needed):
   {"field": "CAS", "condition": "not_empty"}

6. Two conditions: filter on the more selective field, then check the other
   field of each returned record yourself (Examples 4 and 8 above).

Available fields:
- DrugBank ID
- Accession Numbers
- Common name
- CAS
- UNII
- Synonyms
- Standard InChI Key

Each answer carries total_matches, returned_results and results.
"""
)
