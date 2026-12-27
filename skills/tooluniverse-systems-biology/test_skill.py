#!/usr/bin/env python3
"""
Test script for Systems Biology skill
Verifies the complete pipeline works correctly
"""

import os
import re
import sys
import tempfile

# Add parent directory to path to import python_implementation
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from python_implementation import systems_biology_pipeline

def run_pipeline(**arguments):
    """The report of one pipeline run, checked for values that are missing.

    The pipeline writes "N/A" for a field the answer does not have, and the
    tool's own words for a call that failed. Looking for the labels alone is no
    test: they are printed either way.
    """
    with tempfile.TemporaryDirectory() as folder:
        path = systems_biology_pipeline(
            **arguments, output_file=os.path.join(folder, "report.md")
        )
        with open(path) as f:
            content = f.read()
    for line in content.splitlines():
        assert "N/A" not in line and "None" not in line, f"No value: {line}"
        assert not re.match(r"\*(?!\*)", line), f"Failed or empty: {line}"
    return content


def test_gene_list_analysis():
    """Test pathway enrichment with gene list"""
    print("\n" + "="*80)
    print("TEST 1: Gene List Pathway Enrichment")
    print("="*80)

    content = run_pipeline(gene_list=["TP53", "BRCA1", "EGFR", "MYC", "KRAS"])
    # Pathway, P-value, adjusted P-value and genes of the first row.
    assert re.search(
        r"^\| [^|]+ \| \d\.\d\de-\d+ \| \d\.\d\de-\d+ \| [A-Z0-9]+", content, re.M
    ), "No enriched pathway with its P-values"

    print("✅ Test 1 PASSED")

def test_protein_pathways():
    """Test protein-pathway mapping"""
    print("\n" + "="*80)
    print("TEST 2: Protein-Pathway Mapping")
    print("="*80)

    content = run_pipeline(protein_id="P53350")  # PLK1
    section = content.split("## 4. ")[0]
    assert "Polo-like kinase mediated events | R-HSA-156711 | Homo sapiens" in section
    assert "**Reactions/Subpathways**: " in section, "No details of the top pathway"

    print("✅ Test 2 PASSED")

def test_keyword_search():
    """Test keyword-based pathway search"""
    print("\n" + "="*80)
    print("TEST 3: Keyword Pathway Search")
    print("="*80)

    content = run_pipeline(pathway_keyword="apoptosis", organism="Homo sapiens")
    for title, row in (
        ("KEGG Pathways", r"\| \w+\d{5} \| "),
        ("WikiPathways", r"\| WP\d+ \| .+ \| Homo sapiens \|"),
        ("Pathway Commons", r"\| .+ \| .+ \|"),
        ("BioModels", r"\| (?:BIOMD|MODEL)\d+ \| "),
    ):
        assert f"### {title} (" in content, f"{title} gave nothing"
        table = content.split(f"### {title} (")[1].split("###")[0]
        assert re.search(row, table), f"No row for {title}"

    print("✅ Test 3 PASSED")

def test_combined_analysis():
    """Test combined analysis with multiple inputs"""
    print("\n" + "="*80)
    print("TEST 4: Combined Multi-Input Analysis")
    print("="*80)

    content = run_pipeline(
        gene_list=["TP53", "MDM2", "BCL2"],
        protein_id="P04637",  # TP53
        pathway_keyword="autophagy",
    )
    for number in range(1, 5):
        assert f"\n## {number}. " in content, f"Section {number} is missing"

    print("✅ Test 4 PASSED")

def main():
    """Run all tests"""
    print("\n" + "="*80)
    print("SYSTEMS BIOLOGY SKILL TEST SUITE")
    print("="*80)

    tests = [
        ("Gene List Analysis", test_gene_list_analysis),
        ("Protein Pathways", test_protein_pathways),
        ("Keyword Search", test_keyword_search),
        ("Combined Analysis", test_combined_analysis),
    ]

    results = {}
    for name, test_func in tests:
        try:
            test_func()
            results[name] = "✅ PASS"
        except Exception as e:
            print(f"\n❌ EXCEPTION in {name}: {e}")
            results[name] = f"❌ FAIL: {str(e)[:100]}"

    # Summary
    print("\n" + "="*80)
    print("TEST SUMMARY")
    print("="*80)
    for name, result in results.items():
        print(f"{name:30} {result}")

    # Overall status
    all_passed = all("PASS" in result for result in results.values())
    if all_passed:
        print("\n✅ ALL TESTS PASSED - Skill is ready to use!")
        return 0
    else:
        print("\n❌ SOME TESTS FAILED - Please review errors above")
        return 1

if __name__ == "__main__":
    sys.exit(main())
