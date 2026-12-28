#!/usr/bin/env python3
"""
JASPAR Transcription Factor Analysis Example

This example shows how to use the JASPAR tool to query transcription factor
binding site matrices for important regulatory proteins.
"""

import sys
import os
sys.path.append(os.path.join(os.path.dirname(__file__), '..'))

from src.tooluniverse import ToolUniverse

def main():
    # Initialize ToolUniverse
    tu = ToolUniverse()
    
    # Load tools first
    tu.load_tools()
    
    print("🧬 JASPAR Transcription Factor Analysis Examples")
    print("=" * 55)
    
    # Example 1: Find the matrices of one transcription factor
    print("\n1. Finding the matrices of p53 (gene symbol TP53)")
    print("-" * 45)

    result = tu.run({
        "name": "jaspar_search_matrices",
        "arguments": {"name": "TP53", "collection": "CORE"},
    })
    if result["status"] != "success":
        sys.exit(f"❌ Error: {result['error']}")
    matrices = result["data"]["results"]
    print(f"✅ Found {result['data']['count']} matrices")
    for matrix in matrices:
        print(f"   - {matrix['name']} (ID: {matrix['matrix_id']})")

    # Example 2: Read one matrix, with its species and base counts
    matrix_id = matrices[-1]["matrix_id"]
    print(f"\n2. Reading matrix {matrix_id}")
    print("-" * 40)

    result = tu.run({
        "name": "jaspar_get_matrix",
        "arguments": {"matrix_id": matrix_id},
    })
    if result["status"] != "success":
        sys.exit(f"❌ Error: {result['error']}")
    matrix = result["data"]
    counts = matrix["pfm"]
    consensus = "".join(
        max("ACGT", key=lambda base: counts[base][position])
        for position in range(len(counts["A"]))
    )
    print(f"   Species: {', '.join(s['name'] for s in matrix['species'])}")
    print(f"   Family: {', '.join(matrix['family'])}")
    print(f"   Most frequent bases: {consensus}")

    # Example 3: List the matrices of one species
    print("\n3. Listing human matrices")
    print("-" * 40)

    result = tu.run({
        "name": "jaspar_search_matrices",
        "arguments": {"species": "Homo sapiens", "collection": "CORE", "page_size": 5},
    })
    if result["status"] != "success":
        sys.exit(f"❌ Error: {result['error']}")
    print(f"✅ Found {result['data']['count']} matrices, the first ones:")
    for matrix in result["data"]["results"]:
        print(f"   - {matrix['name']} (ID: {matrix['matrix_id']})")


if __name__ == "__main__":
    main()
