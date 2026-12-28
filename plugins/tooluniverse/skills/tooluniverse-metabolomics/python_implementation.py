#!/usr/bin/env python3
"""
Metabolomics Research - Python SDK Implementation
Tested implementation following TDD principles
"""

from tooluniverse import ToolUniverse
from datetime import datetime
import json


def _error(result):
    """What a tool says when it fails: an error is a value, not an exception."""
    return result.get('error') if isinstance(result, dict) else result


def metabolomics_analysis_pipeline(
    metabolite_list=None,
    study_id=None,
    search_query=None,
    organism="Homo sapiens",
    output_file=None
):
    """
    Metabolomics research analysis pipeline.

    Args:
        metabolite_list: List of metabolite names (e.g., ["glucose", "lactate"])
        study_id: MetaboLights or Metabolomics Workbench study ID
        search_query: Keyword to search metabolomics studies
        organism: Organism name (default: "Homo sapiens")
        output_file: Output markdown file path (default: auto-generated)

    Returns:
        Path to generated report file
    """

    tu = ToolUniverse()
    tu.load_tools()

    # Generate output filename
    if output_file is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        if metabolite_list:
            output_file = f"metabolomics_metabolites_{timestamp}.md"
        elif study_id:
            output_file = f"metabolomics_{study_id}_{timestamp}.md"
        elif search_query:
            output_file = f"metabolomics_search_{search_query}_{timestamp}.md"
        else:
            output_file = f"metabolomics_analysis_{timestamp}.md"

    # Initialize report
    report = []
    report.append("# Metabolomics Research Analysis Report\n")
    report.append(f"**Generated**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")

    if metabolite_list:
        report.append(f"**Metabolites**: {', '.join(metabolite_list[:10])}{'...' if len(metabolite_list) > 10 else ''}\n")
    if study_id:
        report.append(f"**Study ID**: {study_id}\n")
    if search_query:
        report.append(f"**Search Query**: {search_query}\n")
    report.append(f"**Organism**: {organism}\n")

    report.append("\n---\n")

    # Phase 1: Metabolite Identification
    if metabolite_list and len(metabolite_list) > 0:
        report.append("\n## 1. Metabolite Identification & Annotation\n")

        for metabolite in metabolite_list[:10]:  # Limit to 10 for report length
            report.append(f"\n### Metabolite: {metabolite}\n")

            # HMDB_search looks the name up in PubChem.
            try:
                result = tu.tools.HMDB_search(
                    operation="search",
                    query=metabolite
                )

                if isinstance(result, dict) and result.get('status') == 'success':
                    results = (result.get('data') or {}).get('results') or []

                    if results:
                        compound = results[0]
                        source = (result.get('metadata') or {}).get('source', 'N/A')
                        report.append(f"**PubChem CID**: {compound.get('pubchem_cid', 'N/A')}\n")
                        report.append(f"**Name**: {compound.get('name', 'N/A')}\n")
                        report.append(f"**Formula**: {compound.get('formula', 'N/A')}\n")
                        report.append(f"**Molecular Weight**: {compound.get('molecular_weight', 'N/A')}\n")
                        report.append(f"**SMILES**: {compound.get('smiles', 'N/A')}\n")
                        report.append(f"**Source**: {source}\n")

                        # PubChem gives no HMDB accession; Metabolomics Workbench does.
                        ids = tu.tools.MetabolomicsWorkbench_get_compound_by_pubchem_cid(
                            input_value=str(compound.get('pubchem_cid')), output_item="all"
                        )
                        if isinstance(ids, dict) and ids.get('status') == 'success':
                            entry = ids.get('data') or {}
                            for key, label in (('hmdb_id', 'HMDB ID'), ('kegg_id', 'KEGG ID')):
                                found = entry.get(key) or 'not in Metabolomics Workbench'
                                report.append(f"**{label}**: {found}\n")
                        else:
                            report.append(f"*No HMDB or KEGG ID: {_error(ids)}*\n")
                    else:
                        report.append(f"*No results found for {metabolite}*\n")
                else:
                    report.append(f"*Metabolite search failed: {_error(result)}*\n")

            except Exception as e:
                report.append(f"*Error searching for {metabolite}: {str(e)[:100]}*\n")

    # Phase 2: Study Retrieval
    if study_id:
        report.append(f"\n## 2. Study Details: {study_id}\n")

        # Try MetaboLights first
        if study_id.startswith('MTBLS'):
            try:
                result = tu.tools.metabolights_get_study(study_id=study_id)
                if isinstance(result, dict) and result.get('status') == 'success':
                    data = result.get('data', {})
                    # The record of the study, and what its authors submitted.
                    study = data.get('mtblsStudy', {})
                    submitted = data.get('isaInvestigation', {})

                    report.append(f"**Database**: MetaboLights\n")
                    report.append(f"**Study ID**: {submitted.get('identifier', 'N/A')}\n")
                    report.append(f"**Title**: {submitted.get('title', 'N/A')}\n")
                    report.append(f"**Study Status**: {study.get('studyStatus', 'N/A')}\n")
                    report.append(f"**Release Date**: {submitted.get('publicReleaseDate', 'N/A')}\n")
                    report.append(f"**Modified Time**: {study.get('modifiedTime', 'N/A')}\n")
                    report.append(f"**HTTP URL**: {study.get('studyHttpUrl', 'N/A')}\n")
                else:
                    report.append(f"*MetaboLights gave no study: {_error(result)}*\n")
            except Exception as e:
                report.append(f"*Error retrieving MetaboLights study: {str(e)[:100]}*\n")

        # Try Metabolomics Workbench
        elif study_id.startswith('ST'):
            try:
                result = tu.tools.MetabolomicsWorkbench_get_study(
                    study_id=study_id,
                    output_item="summary"
                )
                if isinstance(result, dict) and result.get('status') == 'success':
                    report.append(f"**Database**: Metabolomics Workbench\n")
                    for key, value in result.get('data', {}).items():
                        report.append(f"**{key.replace('_', ' ').capitalize()}**: {value}\n")
                else:
                    report.append(f"*Metabolomics Workbench gave no study: {_error(result)}*\n")
            except Exception as e:
                report.append(f"*Error retrieving Workbench study: {str(e)[:100]}*\n")

    # Phase 3: Study Search
    if search_query:
        report.append(f"\n## 3. Study Search: '{search_query}'\n")

        # MetaboLights search
        try:
            result = tu.tools.metabolights_search_studies(query=search_query)
            if isinstance(result, dict) and result.get('status') == 'success':
                # The answer is a list of study ids; ask metabolights_get_study
                # for the title of one.
                data = result.get('data', [])
                if data:
                    shown = data[:15]
                    report.append(
                        f"\n### MetaboLights Studies ({result.get('total_hits')} found,"
                        f" {len(shown)} shown)\n\n"
                    )
                    report.extend(f"- {study}\n" for study in shown)
                else:
                    report.append("\n*No MetaboLights studies found.*\n")
            else:
                report.append(f"\n*MetaboLights search failed: {_error(result)}*\n")
        except Exception as e:
            report.append(f"\n*Error searching MetaboLights: {str(e)[:100]}*\n")

    # Phase 4: Database Statistics (always included)
    report.append("\n## 4. Metabolomics Database Overview\n")

    try:
        result = tu.tools.metabolights_list_studies(size=10)
        if isinstance(result, dict) and result.get('status') == 'success':
            data = result.get('data', [])
            report.append(f"\n**MetaboLights**: {result.get('total_count')} public studies\n")
            report.append(f"**First studies in the list**: {', '.join(data[:5])}\n")
        else:
            report.append(f"\n*MetaboLights gave no list: {_error(result)}*\n")
    except Exception as e:
        report.append(f"\n*Error listing MetaboLights studies: {str(e)[:100]}*\n")

    report.append("\n**Databases this report can use**:\n")
    report.append("- PubChem, through HMDB_search: names, formulas, structures\n")
    report.append("- MetaboLights: public metabolomics repository\n")
    report.append("- Metabolomics Workbench: NIH metabolomics data, HMDB and KEGG IDs\n")

    # Write report to file
    report_content = ''.join(report)
    with open(output_file, 'w') as f:
        f.write(report_content)

    print(f"\n✅ Report generated: {output_file}")
    return output_file


if __name__ == "__main__":
    # Example usage
    print("Metabolomics Research Analysis - Python SDK Implementation")
    print("="*80)

    # Example 1: Metabolite list analysis
    print("\n[Example 1] Metabolite identification...")
    metabolomics_analysis_pipeline(
        metabolite_list=["glucose", "lactate", "pyruvate"],
        output_file="example1_metabolites.md"
    )

    # Example 2: Study retrieval
    print("\n[Example 2] Study analysis...")
    metabolomics_analysis_pipeline(
        study_id="MTBLS1",
        output_file="example2_study.md"
    )

    # Example 3: Study search
    print("\n[Example 3] Study search...")
    metabolomics_analysis_pipeline(
        search_query="diabetes",
        organism="Homo sapiens",
        output_file="example3_search.md"
    )

    print("\n✅ All examples completed!")
