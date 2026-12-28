#!/usr/bin/env python3
"""
Test script for Metabolomics skill
Verifies the complete pipeline works correctly
"""

import os
import re
import sys
import tempfile

# Add parent directory to path to import python_implementation
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from python_implementation import metabolomics_analysis_pipeline

def run_pipeline(**arguments):
    """The report of one pipeline run, checked for values that are missing.

    The pipeline writes "N/A" for a field the answer does not have, and the
    tool's own words for a call that failed. Looking for the labels alone is no
    test: they are printed either way.
    """
    with tempfile.TemporaryDirectory() as folder:
        path = metabolomics_analysis_pipeline(
            **arguments, output_file=os.path.join(folder, "report.md")
        )
        with open(path) as f:
            content = f.read()
    for line in content.splitlines():
        assert "N/A" not in line and "None" not in line, f"No value: {line}"
        assert not re.match(r"\*(?!\*)", line), f"Failed or empty: {line}"
    return content


def test_metabolite_analysis():
    """Test metabolite identification and annotation"""
    print("\n" + "="*80)
    print("TEST 1: Metabolite Analysis")
    print("="*80)

    content = run_pipeline(metabolite_list=["glucose", "lactate"])

    glucose, lactate = content.split("### Metabolite: ")[1:]
    assert "**PubChem CID**: 5793\n" in glucose, "Wrong CID for glucose"
    assert "**Formula**: C6H12O6\n" in glucose, "Wrong formula for glucose"
    assert "**Molecular Weight**: 180.16\n" in glucose, "Wrong weight for glucose"
    assert re.search(r"\*\*HMDB ID\*\*: HMDB\d+\n", glucose), "No HMDB ID"
    assert "**KEGG ID**: C00031\n" in glucose, "Wrong KEGG ID for glucose"
    assert "**SMILES**: " in lactate, "No structure for lactate"

    print("✅ Test 1 PASSED")

def test_study_retrieval():
    """Test study retrieval from MetaboLights and Metabolomics Workbench"""
    print("\n" + "="*80)
    print("TEST 2: Study Retrieval")
    print("="*80)

    content = run_pipeline(study_id="MTBLS1")
    assert "**Study ID**: MTBLS1\n" in content, "Wrong study"
    assert "**Title**: A metabolomic study of urinary changes" in content, "No title"
    assert "**Study Status**: Public\n" in content, "Wrong study status"
    assert "**Release Date**: 2012-02-14\n" in content, "Wrong release date"

    content = run_pipeline(study_id="ST000001")
    assert "**Study title**: Fatb Induction Experiment" in content, "No title"

    print("✅ Test 2 PASSED")

def test_study_search():
    """Test study search functionality"""
    print("\n" + "="*80)
    print("TEST 3: Study Search")
    print("="*80)

    content = run_pipeline(search_query="glucose")
    assert re.search(r"MetaboLights Studies \(\d+ found, 15 shown\)", content)
    assert len(re.findall(r"^- MTBLS\d+$", content, re.M)) == 15, "No study ids"

    print("✅ Test 3 PASSED")

def test_comprehensive_analysis():
    """Test comprehensive analysis with multiple inputs"""
    print("\n" + "="*80)
    print("TEST 4: Comprehensive Analysis")
    print("="*80)

    content = run_pipeline(
        metabolite_list=["glucose", "pyruvate"],
        study_id="MTBLS1",
        search_query="diabetes",
    )
    for number in range(1, 5):
        assert f"\n## {number}. " in content, f"Section {number} is missing"
    assert content.count("### Metabolite:") == 2, "Expected 2 metabolites"
    assert re.search(r"\*\*MetaboLights\*\*: \d+ public studies", content)

    print("✅ Test 4 PASSED")

def main():
    """Run all tests"""
    print("\n" + "="*80)
    print("METABOLOMICS SKILL TEST SUITE")
    print("="*80)

    tests = [
        ("Metabolite Analysis", test_metabolite_analysis),
        ("Study Retrieval", test_study_retrieval),
        ("Study Search", test_study_search),
        ("Comprehensive Analysis", test_comprehensive_analysis),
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
    passed = sum(1 for r in results.values() if "PASS" in r)
    total = len(results)
    pass_rate = (passed / total) * 100

    print(f"\n{'='*80}")
    print(f"PASS RATE: {passed}/{total} ({pass_rate:.0f}%)")
    print(f"{'='*80}")

    if pass_rate == 100:
        print("\n✅ ALL TESTS PASSED - Skill is ready to use!")
        return 0
    else:
        print("\n⚠️  SOME TESTS FAILED - Review failures before release")
        return 1

if __name__ == "__main__":
    sys.exit(main())
