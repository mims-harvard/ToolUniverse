import itertools
import json
import requests

try:
    import networkx as nx

    HAS_NETWORKX = True
except ImportError:  # pragma: no cover - optional dependency
    HAS_NETWORKX = False
from .base_tool import BaseTool
from .extras import install_hint
from .tool_registry import register_tool
from .logging_config import get_logger

logger = get_logger("EnrichrTool")


# Names and identifiers a gene may be given by.
_GENE_SCOPES = "symbol,alias,prev_symbol,entrezgene,ensembl.gene,uniprot,refseq"


@register_tool("EnrichrTool")
class EnrichrTool(BaseTool):
    """
    Tool to perform gene enrichment analysis using Enrichr.
    """

    # Default enrichment libraries used when the caller does not specify any
    # (or passes an empty list).
    DEFAULT_LIBS = [
        "WikiPathways_2024_Human",
        "Reactome_Pathways_2024",
        "MSigDB_Hallmark_2020",
        "GO_Molecular_Function_2023",
        "GO_Biological_Process_2023",
    ]

    # The gene/term graph is almost complete bipartite, so the number of simple paths
    # between two nodes grows factorially with the number of genes: 3 genes take
    # ~2 s, 5 genes ~8 s, 7 genes run for minutes and 9 exhaust memory (the tool used
    # to list() every path just to keep the best 20 or 5). Enumeration is capped; the
    # result says so (metadata.paths_truncated) when a cap was hit.
    #
    # The caps alone do not bound the work. They count paths found, and the search
    # also walks every dead end: when a gene shares no enriched term with the target,
    # or few of the walks reach it, it explores a factorial number of them without
    # finding the next path. 4 genes took 29 s of CPU and 8 DNA-repair genes ran for
    # over 3 minutes. MAX_PATH_EDGES bounds the walk itself: gene - term - gene - term
    # - gene is the longest route that still says something about two genes, sharing a
    # term or being linked through one other gene.
    MAX_PATH_EDGES = 4
    MAX_PATHS_BETWEEN_GENES = 20000
    MAX_PATHS_PER_TERM = 2000
    # Beyond this many genes only a gene's own terms are listed as connections:
    # routes through other genes made 40 genes a 650 KB answer.
    MAX_GENES_FOR_INDIRECT_CONNECTIONS = 15

    # Only the strongest few enriched terms per library become graph nodes --
    # Enrichr routinely returns a hundred or more significant terms for one
    # library (KEGG alone gave 111 at adj. p < 0.05 for an 8-gene list), and
    # putting them all in the graph would feed the factorial path blow-up the
    # caps above exist to stop. The rest are dropped on purpose, but the drop
    # has to be disclosed: the result reports how many terms each library
    # actually had (metadata.enriched_terms_available) and that only this many
    # entered the graph (metadata.terms_per_library_cap / terms_truncated), so
    # a caller is not left reading five pathways as if they were the whole
    # enrichment.
    MAX_TERMS_PER_LIBRARY = 5

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self._paths_truncated = False
        self._library_term_counts = {}
        self._library_rows = {}
        self._library_errors = {}
        self._gene_notes = {}
        # Constants
        self.enrichr_url = "https://maayanlab.cloud/Enrichr/addList"
        self.enrichment_url = "https://maayanlab.cloud/Enrichr/enrich"

    def run(self, arguments):
        """Main entry point for the tool."""
        if not HAS_NETWORKX:
            return {
                "status": "error",
                "error": f"networkx is required for this tool. {install_hint('stats', 'networkx')}",
            }
        genes = arguments.get("gene_list")
        if not isinstance(genes, list) or len(genes) < 2:
            return {
                "status": "error",
                "error": "gene_list must hold at least two genes.",
            }
        # ``libs`` defaults to a broad set of pathway/ontology libraries. An
        # explicitly-supplied empty list (e.g. ``"libs": []``) is treated as
        # "use the default" rather than "query nothing" -- otherwise a valid
        # call would silently return an empty enrichment wrapped in success.
        libs = arguments.get("libs") or self.DEFAULT_LIBS
        top_terms = min(max(int(arguments.get("top_terms") or 10), 1), 500)
        self._paths_truncated = False
        self._library_term_counts = {}
        self._library_rows = {}
        self._library_errors = {}
        self._gene_notes = {}
        try:
            connected_path, connections = self.enrichr_api(genes, libs)
        except (requests.RequestException, ValueError, KeyError) as e:
            return {"status": "error", "error": f"Enrichr request failed: {e}"}
        if self._library_errors and not self._library_rows:
            return {
                "status": "error",
                "error": "Enrichr answered for none of the libraries: "
                + "; ".join(f"{k}: {v}" for k, v in self._library_errors.items()),
            }
        term_counts = dict(self._library_term_counts)
        terms_truncated = any(
            n > self.MAX_TERMS_PER_LIBRARY for n in term_counts.values()
        )
        return {
            "status": "success",
            "data": {
                "connected_paths": connected_path,
                "connections": connections,
                "enriched_terms": {
                    library: [self._term_record(row) for row in rows[:top_terms]]
                    for library, rows in self._library_rows.items()
                },
            },
            "metadata": {
                "top_terms": top_terms,
                **self._gene_notes,
                # Libraries missing from this answer because their request failed.
                **(
                    {"failed_libraries": self._library_errors}
                    if self._library_errors
                    else {}
                ),
                "source": "Enrichr (maayanlab.cloud)",
                "libraries": list(libs),
                "gene_count": len(genes) if genes else 0,
                "paths_truncated": self._paths_truncated,
                "max_path_edges": self.MAX_PATH_EDGES,
                # The graph is built from at most MAX_TERMS_PER_LIBRARY enriched
                # terms per library; enriched_terms_available is how many terms
                # Enrichr actually returned for each one, so the caller can see
                # how much of the enrichment the connectivity graph is built on.
                "terms_per_library_cap": self.MAX_TERMS_PER_LIBRARY,
                "enriched_terms_available": term_counts,
                "terms_truncated": terms_truncated,
            },
        }

    @staticmethod
    def _term_record(row):
        """An Enrichr row: rank, term, p, odds ratio, combined score, genes, adjusted p."""
        record = {
            "rank": row[0],
            "term": row[1],
            "p_value": row[2],
            "odds_ratio": row[3],
            "combined_score": row[4],
            "overlapping_genes": row[5],
        }
        if len(row) > 6:
            record["adjusted_p_value"] = row[6]
        return record

    def _official_symbols(self, genes):
        """{gene as given: official human symbol}, from one MyGene.info request.

        A gene MyGene.info does not know stays as given, and is named in the
        metadata.
        """
        symbols = {gene: gene for gene in genes}
        try:
            response = requests.post(
                "https://mygene.info/v3/query",
                data={
                    "q": ",".join(genes),
                    "scopes": _GENE_SCOPES,
                    "fields": "symbol,alias",
                    "species": "human",
                },
                timeout=30,
            )
            response.raise_for_status()
            hits = response.json()
        except (requests.RequestException, ValueError) as e:
            self._gene_notes["gene_name_check"] = (
                f"MyGene.info did not answer ({e}); genes were sent as given, "
                "so aliases may have been missed."
            )
            return symbols
        best = {}
        for hit in hits if isinstance(hits, list) else []:
            symbol = hit.get("symbol")
            if not symbol:
                continue
            # The gene called exactly that comes before one with it as an alias.
            exact = symbol.upper() == str(hit.get("query")).upper()
            if exact or hit["query"] not in best:
                best[hit["query"]] = symbol
        symbols.update({g: best[g] for g in genes if g in best})
        unknown = [g for g in genes if g not in best]
        renamed = {g: s for g, s in symbols.items() if g != s}
        if unknown:
            self._gene_notes["unrecognized_genes"] = unknown
        if renamed:
            self._gene_notes["renamed_genes"] = renamed
        return symbols

    def submit_gene_list(self, gene_list):
        """
        Submit the gene list to Enrichr and return the user list ID.

        Parameters
            gene_list (str): Newline-separated string of gene names.

        Returns
            str: The user list ID from Enrichr.
        """
        payload = {
            "list": (None, gene_list),
            "description": (None, f"Gene list for {gene_list}"),
        }
        response = requests.post(self.enrichr_url, files=payload, timeout=30)

        response.raise_for_status()

        return json.loads(response.text)["userListId"]

    def get_enrichment_results(self, user_list_id, library):
        """
        Fetch enrichment results for a specific library.

        Parameters
            user_list_id (str): The user list ID from Enrichr.
            library (str): The name of the enrichment library.

        Returns
            dict: The enrichment results.
        """
        query_string = f"?userListId={user_list_id}&backgroundType={library}"
        response = requests.get(self.enrichment_url + query_string, timeout=60)

        if not response.ok:
            return f"HTTP {response.status_code}"

        return json.loads(response.text)

    def build_graph(self, genes, enrichment_results):
        """
        Initialize and build the graph with gene nodes and enriched terms.

        Parameters
            genes (list): List of gene names.
            enrichment_results (dict): Dictionary of enrichment results by library.

        Returns
            networkx.Graph: The constructed graph.
        """
        G = nx.Graph()

        # Add gene nodes
        for gene in genes:
            G.add_node(gene, type="gene")

        # Add enriched terms and edges
        for library, results in enrichment_results.items():
            for term in results:
                term_name = term[1]
                associated_genes = term[5]
                G.add_node(term_name, type="term", library=library)

                for gene in associated_genes:
                    if gene in genes:
                        G.add_edge(gene, term_name, weight=round(term[4], 2))

        return G

    def _simple_paths(self, G, source, target, max_paths=None, max_edges=None):
        """Simple paths from source to target, at most ``max_paths`` of them."""
        paths = nx.all_simple_paths(
            G, source=source, target=target, cutoff=max_edges or self.MAX_PATH_EDGES
        )
        if max_paths is None:
            return list(paths)
        found = list(itertools.islice(paths, max_paths + 1))
        if len(found) > max_paths:
            self._paths_truncated = True
            found = found[:max_paths]
        return found

    def rank_paths_by_weight(self, G, source, target, max_paths=None):
        """
        Find and rank paths between source and target based on total edge weight.

        Parameters
            G (networkx.Graph): The graph to search.
            source (str): The source node.
            target (str): The target node.

        Returns
            list: List of tuples (path, weight) sorted by weight descending.
        """
        all_paths = self._simple_paths(G, source, target, max_paths)
        path_weights = []

        for path in all_paths:
            total_weight = sum(
                G[path[i]][path[i + 1]].get("weight", 1) for i in range(len(path) - 1)
            )
            path_weights.append((path, total_weight))

        return sorted(path_weights, key=lambda x: x[1], reverse=True)

    def rank_paths_to_term(self, G, gene, term, max_paths=None, max_edges=None):
        """
        Find and rank paths from each gene to a specified term based on total edge weight.

        Parameters
            G (networkx.Graph): The graph to search.
            gene (str): The source gene.
            term (str): The target term.

        Returns
            list or None: List of tuples (path, weight) sorted by weight descending, or None if no paths.
        """
        # Genes and terms alternate, so a route from a gene to a term has an odd number
        # of edges; a fourth would only walk dead ends.
        all_paths = self._simple_paths(
            G, gene, term, max_paths, max_edges or self.MAX_PATH_EDGES - 1
        )
        path_weights = []

        for path in all_paths:
            total_weight = sum(
                G[path[i]][path[i + 1]].get("weight", 1) for i in range(len(path) - 1)
            )
            path_weights.append((path, total_weight))

        if len(path_weights) != 0:
            return sorted(path_weights, key=lambda x: x[1], reverse=True)
        return None

    def enrichr_api(self, genes, libs):
        """
        Main API function to perform gene enrichment analysis.

        Parameters
            genes (list): List of gene names.
            libs (list): List of enrichment libraries to use.

        Returns
            tuple: (connected_path, connections) dictionaries.
        """
        # Convert each gene to its official name and log the result
        symbols = self._official_symbols(genes)
        genes = list(dict.fromkeys(symbols[gene] for gene in genes))
        logger.debug("Official gene names: %s", genes)

        # Ensure at least two genes are provided for path ranking
        if len(genes) < 2:
            raise ValueError(
                "At least two different genes are required to rank paths between genes."
            )

        # Prepare the gene list for Enrichr submission
        gene_list_str = "\n".join(genes)
        user_list_id = self.submit_gene_list(gene_list_str)

        # Retrieve enrichment results for each specified library
        enrichment_results = {}
        for library in libs:
            results = self.get_enrichment_results(user_list_id, library)
            # ``get_enrichment_results`` returns a dict keyed by library name,
            # {} for a library it does not have, or an error string on failure.
            if not isinstance(results, dict) or library not in results:
                self._library_errors[library] = (
                    results
                    if isinstance(results, str)
                    else "Enrichr has no library of this name"
                )
                continue
            lib_rows = results[library]
            self._library_rows[library] = lib_rows
            # Record how many enriched terms the library actually had before
            # the cap, so the drop can be disclosed in the metadata.
            self._library_term_counts[library] = len(lib_rows)
            # Keep only the strongest few terms as graph nodes (see
            # MAX_TERMS_PER_LIBRARY); the rest are dropped on purpose and the
            # count above records what was there.
            enrichment_results[library] = lib_rows[: self.MAX_TERMS_PER_LIBRARY]

        # Build the graph from the gene list and enrichment results
        G = self.build_graph(genes, enrichment_results)

        # Rank paths from the first gene to the second (limit to top 20)
        ranked_paths = self.rank_paths_by_weight(
            G, genes[0], genes[1], self.MAX_PATHS_BETWEEN_GENES
        )
        connected_path = {}
        for path, weight in ranked_paths[:20]:
            connected_path[f"Path: {path}"] = f"Total Weight: {weight}"

        # Compute connectivity data for each gene and enrichment term. Only
        # "term" nodes are valid targets here -- if every node in G were
        # considered, each gene would trivially "connect" to itself (a
        # zero-length, zero-weight self-path) and other genes would need no
        # path at all, cluttering the output with meaningless zero-weight
        # entries instead of real gene-to-pathway connectivity.
        term_nodes = [n for n, d in G.nodes(data=True) if d.get("type") == "term"]
        direct_only = len(genes) > self.MAX_GENES_FOR_INDIRECT_CONNECTIONS
        if direct_only:
            self._gene_notes["connections_scope"] = (
                f"More than {self.MAX_GENES_FOR_INDIRECT_CONNECTIONS} genes: "
                "connections holds only the terms each gene belongs to itself."
            )
        connections = {}
        for gene in genes:
            for term in term_nodes:
                paths_to_term = self.rank_paths_to_term(
                    G,
                    gene,
                    term,
                    self.MAX_PATHS_PER_TERM,
                    1 if direct_only else None,
                )
                if paths_to_term is not None:
                    connections[f"Connectivity: {gene} - {term}"] = paths_to_term[:5]

        # Check for empty outputs and print helper messages
        if not connected_path:
            logger.debug(
                "[Enrichr] No ranked paths were found between the gene pair %s.", genes
            )

        if not connections:
            logger.debug(
                "[Enrichr] No connection between genes and terms in the enriched graph of %s.",
                genes,
            )

        return connected_path, connections
