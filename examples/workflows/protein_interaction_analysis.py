#!/usr/bin/env python3
"""
Protein Interaction Analysis Workflow

Professional protein-protein interaction analysis pipeline using HumanBase
for comprehensive network analysis and functional annotation.
"""

from tooluniverse.tools import (
    humanbase_ppi_analysis,
    HPA_search_genes_by_query,
    GO_get_annotations_for_gene,
    enrichr_gene_enrichment_analysis,
)


def answer_data(answer):
    """The data of a tool answer. A tool reports an error as a value."""
    if answer.get("status") != "success":
        raise RuntimeError(answer.get("error"))
    return answer["data"]


def protein_interaction_analysis_workflow(gene_list: list, tissue: str = "breast", interaction_type: str = "co-expression"):
    """
    Comprehensive protein-protein interaction analysis workflow.

    Args:
        gene_list: List of genes to analyze
        tissue: Tissue type for analysis
        interaction_type: Type of interaction to analyze

    Returns:
        dict: Structured results with PPI network, annotations, and pathway analysis
    """
    print(f"=== Protein Interaction Analysis Workflow ===")
    print(f"Analyzing {len(gene_list)} genes in {tissue} tissue")

    results = {
        "input_genes": gene_list,
        "tissue": tissue,
        "interaction_type": interaction_type,
        "ppi_network": None,
        "gene_annotations": {},
        "pathway_enrichment": {},
        "network_stats": {},
    }

    # Step 1: Gene validation and Ensembl ID mapping
    print("\n1. Validating genes and mapping to Ensembl IDs...")
    ensembl_ids = []
    for gene in gene_list:
        print(f"   Validating {gene}...")
        
        try:
            genes = answer_data(HPA_search_genes_by_query(search_query=gene))['genes']
            if genes:
                gene_info = genes[0]
                ensembl_id = gene_info['ensembl_id']
                ensembl_ids.append(ensembl_id)
                print(f"     Mapped to Ensembl ID: {ensembl_id}")
                
                # Store gene annotation
                results["gene_annotations"][gene] = {
                    "ensembl_id": ensembl_id,
                    "gene_name": gene_info['gene_name']
                }
            else:
                print(f"     Warning: Could not find Ensembl ID for {gene}")
        except Exception as e:
            print(f"     Error validating {gene}: {str(e)}")

    if not ensembl_ids:
        print("   Error: No valid Ensembl IDs found")
        return results

    # Step 2: Protein-protein interaction analysis
    print(f"\n2. Analyzing protein-protein interactions...")
    print(f"   Using {len(ensembl_ids)} genes for PPI analysis")
    
    try:
        # HumanBase takes gene symbols. string_mode=False returns a NetworkX graph.
        symbols = [a["gene_name"] for a in results["gene_annotations"].values()]
        ppi_analysis = answer_data(humanbase_ppi_analysis(
            gene_list=symbols,
            tissue=tissue,
            max_node=10,
            interaction=interaction_type,
            string_mode=False
        ))
        
        if ppi_analysis:
            print("   PPI network analysis completed")
            results["ppi_network"] = ppi_analysis
            
            # Extract network statistics
            graph = ppi_analysis["graph"]
            results["network_stats"] = {
                "total_nodes": graph.number_of_nodes(),
                "total_edges": graph.number_of_edges(),
                "input_genes_in_network": len([s for s in symbols if s in graph])
            }
            print(f"     Network nodes: {graph.number_of_nodes()}")
            print(f"     Network edges: {graph.number_of_edges()}")
            print(f"     Input genes in network: {results['network_stats']['input_genes_in_network']}")
        else:
            print("   No PPI network found")
    except Exception as e:
        print(f"   Error in PPI analysis: {str(e)}")

    # Step 3: Gene annotation analysis
    print("\n3. Analyzing gene annotations...")
    for gene, annotation in results["gene_annotations"].items():
        print(f"   Getting GO annotations for {gene}...")
        
        try:
            go_annotations = answer_data(GO_get_annotations_for_gene(gene_id=annotation["gene_name"]))
            if go_annotations:
                print(f"     Found {len(go_annotations)} GO annotations")
                annotation["go_annotations"] = go_annotations
            else:
                annotation["go_annotations"] = []
        except Exception as e:
            print(f"     Error getting GO annotations: {str(e)}")
            annotation["go_annotations"] = []

    # Step 4: Pathway enrichment analysis
    print("\n4. Performing pathway enrichment analysis...")
    gene_symbols = [annotation["gene_name"] for annotation in results["gene_annotations"].values()]
    
    if gene_symbols:
        enrichment_libs = [
            "GO_Biological_Process_2023",
            "GO_Molecular_Function_2023",
            "MSigDB_Hallmark_2020",
            "Reactome_Pathways_2024",
            "KEGG_2021_Human"
        ]
        
        try:
            pathway_analysis = answer_data(enrichr_gene_enrichment_analysis(
                gene_list=gene_symbols,
                libs=enrichment_libs
            ))["enriched_terms"]
            
            if pathway_analysis:
                print("   Pathway enrichment completed")
                for lib in enrichment_libs:
                    if lib in pathway_analysis:
                        # Filter significant terms (q<0.05)
                        terms = pathway_analysis[lib]
                        filtered = []
                        for t in terms:
                            adj = t.get("adjusted_p_value") or t.get("Adjusted P-value")
                            if adj is None or adj < 0.05:
                                filtered.append(t)
                        results["pathway_enrichment"][lib] = filtered
                        print(f"     {lib}: {len(filtered)} enriched pathways (q<0.05)")
        except Exception as e:
            print(f"   Error in pathway enrichment: {str(e)}")

    # Step 5: Network analysis summary
    print("\n5. Generating network analysis summary...")
    if results["ppi_network"]:
        # The sum of the edge weights: in a small network every gene is connected
        # to every other one, so the number of edges says little.
        connected = results["ppi_network"]["graph"].degree(weight="weight")
        sorted_genes = sorted(connected, key=lambda x: x[1], reverse=True)
        results["network_stats"]["highly_connected_genes"] = sorted_genes[:5]
        print(f"     Top connected genes: {[g[0] for g in sorted_genes[:3]]}")

    print("\n=== Protein Interaction Analysis Workflow Complete ===")
    return results


if __name__ == "__main__":
    # Example usage
    results = protein_interaction_analysis_workflow(
        gene_list=["BRCA1", "BRCA2", "TP53", "PTEN", "PIK3CA"],
        tissue="breast",
        interaction_type="co-expression"
    )
    
    print(f"\nResults summary:")
    print(f"- Input genes: {len(results['input_genes'])}")
    print(f"- Tissue: {results['tissue']}")
    print(f"- Network nodes: {results['network_stats'].get('total_nodes', 'N/A')}")
    print(f"- Network edges: {results['network_stats'].get('total_edges', 'N/A')}")
    print(f"- Pathway enrichment: {len(results['pathway_enrichment'])} libraries")

