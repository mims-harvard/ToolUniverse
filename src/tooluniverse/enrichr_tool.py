import itertools
import json
import requests
import urllib.parse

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
        # ``libs`` defaults to a broad set of pathway/ontology libraries. An
        # explicitly-supplied empty list (e.g. ``"libs": []``) is treated as
        # "use the default" rather than "query nothing" -- otherwise a valid
        # call would silently return an empty enrichment wrapped in success.
        libs = arguments.get("libs") or self.DEFAULT_LIBS
        self._paths_truncated = False
        self._library_term_counts = {}
        connected_path, connections = self.enrichr_api(genes, libs)
        term_counts = dict(self._library_term_counts)
        terms_truncated = any(
            n > self.MAX_TERMS_PER_LIBRARY for n in term_counts.values()
        )
        return {
            "status": "success",
            "data": {
                "connected_paths": connected_path,
                "connections": connections,
            },
            "metadata": {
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

    def get_official_gene_name(self, gene_name):
        """
        Retrieve the official gene symbol for a given gene name or synonym using the MyGene.info API.

        Parameters
            gene_name (str): The gene name or synonym to query.

        Returns
            str: The official gene symbol if found; otherwise, raises an Exception.
        """
        # URL-encode the gene_name to handle special characters
        encoded_gene_name = urllib.parse.quote(gene_name)
        url = f"https://mygene.info/v3/query?q={encoded_gene_name}&fields=symbol,alias&species=human"

        response = requests.get(url, timeout=30)
        if response.status_code != 200:
            return f"Error querying MyGene.info API: {response.status_code}"

        data = response.json()
        hits = data.get("hits", [])
        if not hits:
            return f"No data found for: {gene_name}. Please check the gene name and try again."

        # Attempt to find an exact match in the official symbol or among aliases.
        for hit in hits:
            symbol = hit.get("symbol", "")
            if symbol.upper() == gene_name.upper():
                logger.debug(
                    "[enrichr_api] Using the official gene name: '%s' instead of %s",
                    symbol,
                    gene_name,
                )
                return symbol
            aliases = hit.get("alias", [])
            if any(gene_name.upper() == alias.upper() for alias in aliases):
                logger.debug(
                    "[enrichr_api] Using the official gene name: '%s' instead of %s",
                    symbol,
                    gene_name,
                )
                return symbol

        # If no exact match is found, return the symbol of the top hit.
        top_hit = hits[0]
        symbol = top_hit.get("symbol", None)
        if symbol:
            logger.debug(
                "[enrichr_api] Using the official gene name: '%s' instead of %s",
                symbol,
                gene_name,
            )
            return symbol
        else:
            return f"No official gene symbol found for: {gene_name}. Please ensure it is correct."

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

        if not response.ok:
            return "Error submitting gene list to Enrichr"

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
            return f"Error fetching enrichment results for {library}"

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

    def rank_paths_to_term(self, G, gene, term, max_paths=None):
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
            G, gene, term, max_paths, self.MAX_PATH_EDGES - 1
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
        genes = [self.get_official_gene_name(gene) for gene in genes]
        logger.debug("Official gene names: %s", genes)

        # Ensure at least two genes are provided for path ranking
        if len(genes) < 2:
            raise ValueError(
                "At least two genes are required to rank paths between genes."
            )

        # Prepare the gene list for Enrichr submission
        gene_list_str = "\n".join(genes)
        user_list_id = self.submit_gene_list(gene_list_str)

        # Retrieve enrichment results for each specified library
        enrichment_results = {}
        for library in libs:
            results = self.get_enrichment_results(user_list_id, library)
            # ``get_enrichment_results`` returns a dict keyed by library name,
            # or an error string on failure -- treat the latter as "no terms".
            lib_rows = results.get(library, []) if isinstance(results, dict) else []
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
        connections = {}
        for gene in genes:
            for term in term_nodes:
                paths_to_term = self.rank_paths_to_term(
                    G, gene, term, self.MAX_PATHS_PER_TERM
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
