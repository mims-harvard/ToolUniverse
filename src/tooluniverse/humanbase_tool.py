import difflib
import json
import sys

try:
    import networkx as nx

    HAS_NETWORKX = True
except ImportError:  # pragma: no cover - optional dependency
    HAS_NETWORKX = False
import requests
from .base_tool import BaseTool
from .exact_match import NotOneRecord, the_one_named
from .extras import install_hint
from .response_cache import cached_text
from .tool_registry import register_tool


# HumanBase's own catalogue of the contexts (tissues, cell types and
# biological processes) it has integrated networks for. It is read only to
# answer a 404, so an unrecognised slug can be named as a naming problem
# instead of being blamed on the service.
HUMANBASE_INTEGRATIONS_URL = "https://hb.flatironinstitute.org/api/integrations/"

# How many near-matching context names a refusal offers.
CONTEXTS_SUGGESTED = 10


def humanbase_contexts(giant_version):
    """Every context slug HumanBase serves networks for, or None if unknown.

    Measured live on 2026-12-29: ``/api/integrations/?giant_version=v1``
    answers with 625 records, each ``{"slug": ..., "context": {"title": ...}}``.
    Kept for an hour by ``response_cache`` so a run of refusals costs one
    download.
    """
    params = {"giant_version": giant_version}

    def fetch():
        response = requests.get(HUMANBASE_INTEGRATIONS_URL, params=params, timeout=30)
        response.raise_for_status()
        return response.text

    try:
        records = json.loads(cached_text(HUMANBASE_INTEGRATIONS_URL, params, fetch))
    except (requests.exceptions.RequestException, ValueError):
        return None
    if not isinstance(records, list):
        return None
    return sorted(
        {
            record["slug"]
            for record in records
            if isinstance(record, dict) and isinstance(record.get("slug"), str)
        }
    )


def similar_contexts(asked, slugs, limit=CONTEXTS_SUGGESTED):
    """The context slugs closest to ``asked``, nearest first."""
    asked = str(asked).lower()
    close = difflib.get_close_matches(asked, slugs, n=limit, cutoff=0.6)
    if len(close) < limit:
        for slug in slugs:
            if slug in close:
                continue
            if asked in slug or slug in asked:
                close.append(slug)
            if len(close) >= limit:
                break
    return close[:limit]


# An edge can cite hundreds of datasets -- 479 for TP53-MDM2 in the global
# network -- so the report names this many, strongest posterior first.
EVIDENCE_DATASETS_NAMED = 8


def _top_evidence_datasets(datasets, limit):
    """The datasets behind one interaction, strongest first.

    Each record says which database it is, what kind of evidence it provides
    (`etype.title`: "Interaction", "Co-expression") and the posterior it
    contributed. The report had the count and none of that.
    """
    rows = []
    for dataset in datasets if isinstance(datasets, list) else []:
        if not isinstance(dataset, dict):
            continue
        etype = dataset.get("etype") or {}
        posterior = dataset.get("posterior")
        rows.append(
            {
                "title": dataset.get("title"),
                "identifier": dataset.get("identifier"),
                "evidence_type": etype.get("title")
                if isinstance(etype, dict)
                else None,
                "posterior": posterior if isinstance(posterior, (int, float)) else None,
            }
        )
    rows.sort(key=lambda row: (row["posterior"] is None, -(row["posterior"] or 0.0)))
    return rows[:limit]


def _coerce_gene_list(raw):
    """Turn agent-supplied gene input into a list of symbols.

    LLMs often pass a single string such as ``"TP53"`` or ``"BRCA1,TP53"``.
    Iterating that string would query one character at a time.
    """
    if raw is None:
        return None
    if isinstance(raw, str):
        genes = [
            part.strip() for part in raw.replace(";", ",").split(",") if part.strip()
        ]
        return genes or None
    if isinstance(raw, (list, tuple)):
        genes = []
        for item in raw:
            if item is None:
                continue
            # A list element can itself carry several symbols, e.g.
            # ["BRCA1,TP53"]. Left whole it is fuzzy-resolved to one unrelated
            # gene (BRIP1), returning a network the caller never asked for.
            for part in str(item).replace(";", ",").split(","):
                text = part.strip()
                if text:
                    genes.append(text)
        return genes or None
    text = str(raw).strip()
    return [text] if text else None


@register_tool("HumanBaseTool")
class HumanBaseTool(BaseTool):
    """
    Tool to retrieve protein-protein interactions and biological processes from HumanBase.
    """

    EVIDENCE_DATASET_REQUEST_LIMIT = 1000

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self._resolutions = {}
        self._unresolved = []
        self._refusals = []
        self._last_retrieval_metadata = {}

    def _note_resolution(self, requested, symbol):
        """Record a symbol substitution and report it away from stdout.

        The substitution is the only signal that the network returned is not
        the one asked for, so it also travels back in the payload rather than
        living solely in a printed line.
        """
        self._resolutions[requested] = symbol
        if symbol.upper() != requested.upper():
            print(
                f"[humanbase_tool] Using the official gene name: "
                f"'{symbol}' instead of {requested}",
                file=sys.stderr,
                flush=True,
            )

    def run(self, arguments):
        """Main entry point for the tool."""
        if not HAS_NETWORKX:
            return {
                "status": "error",
                "error": f"networkx is required for this tool. {install_hint('stats', 'networkx')}",
            }
        self._resolutions = {}
        self._unresolved = []
        self._refusals = []
        # Feature-111A-007: 'genes' as alias for 'gene_list'
        gene_list = _coerce_gene_list(arguments.get("gene_list")) or _coerce_gene_list(
            arguments.get("genes")
        )
        tissue = arguments.get("tissue", "brain")
        max_node = arguments.get("neighbor_count")
        if max_node is None:
            max_node = arguments.get("max_node")
        if max_node is None:
            max_node = arguments.get("top_n")
        if max_node is None:
            max_node = 10
        interaction = arguments.get("interaction", None)
        string_mode = arguments.get("string_mode", True)

        if not gene_list:
            return {
                "status": "error",
                "error": "`gene_list` is required (gene symbols, or a comma-separated string).",
            }
        if not isinstance(tissue, str) or not tissue.strip():
            return {"status": "error", "error": "tissue must be a non-empty string"}
        if (
            isinstance(max_node, bool)
            or not isinstance(max_node, int)
            or not 1 <= max_node <= 100
        ):
            return {
                "status": "error",
                "error": (
                    "neighbor_count (or legacy max_node/top_n) must be an integer "
                    "from 1 to 100"
                ),
            }
        allowed_interactions = {
            "co-expression",
            "protein-domain",
            "sequence-similarity",
            "interaction",
            "tf-binding",
            "gsea-microrna-targets",
            "gsea-perturbations",
        }
        if interaction is not None and interaction not in allowed_interactions:
            return {
                "status": "error",
                "error": "interaction must be one of: {}".format(
                    ", ".join(sorted(allowed_interactions))
                ),
            }
        if not isinstance(string_mode, bool):
            return {"status": "error", "error": "string_mode must be a boolean"}

        try:
            graph, bp_collection = self.humanbase_ppi_retrieve(
                gene_list, tissue, max_node, interaction
            )
        except (requests.exceptions.RequestException, ValueError, TypeError) as exc:
            self._last_retrieval_metadata = {
                "requested_genes": gene_list,
                "complete": False,
                "retrieval_error": str(exc),
            }
            return {
                "status": "error",
                "error": f"HumanBase retrieval failed: {exc}",
                "query": {"genes": gene_list, "tissue": tissue},
                "metadata": self._last_retrieval_metadata,
            }

        if graph.number_of_nodes() == 0:
            if self._unresolved:
                # Blaming the API or the tissue for what is almost always a
                # mistyped symbol sends the caller after the wrong problem.
                unresolved = ", ".join(repr(name) for name in self._unresolved)
                error = " ".join(
                    [
                        f"Could not resolve {unresolved} to one human gene. Check the "
                        "symbol (official symbols and common synonyms both work, "
                        "e.g. 'TP53' or 'p53').",
                        *self._refusals,
                    ]
                )
            elif self._last_retrieval_metadata.get("network_status_code") == 404:
                error = self._unknown_context_error(tissue)
            else:
                error = (
                    "HumanBase answered, but with no interaction data for "
                    f"{', '.join(gene_list)} in '{tissue}'. The context exists "
                    "(HumanBase did not refuse it), so either these genes have "
                    "no edge in it at this neighbour count or the service is "
                    "having trouble. Try STRING_get_interaction_partners as an "
                    "alternative."
                )
            return {
                "status": "error",
                "error": error,
                "query": {"genes": gene_list, "tissue": tissue},
                "unresolved_genes": self._unresolved,
                "biological_processes": bp_collection,
                "metadata": self._last_retrieval_metadata,
            }

        # A gene left out of the network is part of the answer.
        left_out = {}
        if self._unresolved:
            left_out["unresolved_genes"] = self._unresolved
            self._last_retrieval_metadata["gene_resolution_error"] = " ".join(
                self._refusals
            )

        if string_mode:
            result = self._convert_to_string(graph, bp_collection, gene_list, tissue)
            return {
                "status": "success",
                "data": result,
                "resolved_genes": dict(self._resolutions),
                **left_out,
                "metadata": self._last_retrieval_metadata,
            }
        else:
            # For non-string mode, return structured data
            return {
                "status": "success",
                "data": {"graph": graph, "biological_processes": bp_collection},
                "resolved_genes": dict(self._resolutions),
                **left_out,
                "metadata": self._last_retrieval_metadata,
            }

    def _gene_named(self, gene_name):
        """(symbol, Entrez id) of the one human gene called ``gene_name``.

        Its official symbol first, then an alias, then its full name. Raises
        ``NotOneRecord`` when several genes share the name, or none has it.
        """
        name = gene_name.replace("\\", " ").replace('"', " ")
        response = requests.get(
            "https://mygene.info/v3/query",
            params={
                "q": f'symbol:"{name}" OR alias:"{name}" OR name:"{name}"',
                "fields": "symbol,alias,name,entrezgene",
                "species": "human",
                "size": 100,
            },
            timeout=15,
        )
        response.raise_for_status()

        def aliases(hit):
            alias = hit.get("alias") or []
            return [alias] if isinstance(alias, str) else alias

        gene, _ = the_one_named(
            gene_name,
            [h for h in response.json().get("hits", []) if h.get("entrezgene")],
            (
                lambda h: [h.get("symbol"), h["entrezgene"]],
                aliases,
                lambda h: [h.get("name")],
            ),
            id_of=lambda h: str(h["entrezgene"]),
            describe=lambda h: f"{h.get('symbol')} (Entrez {h['entrezgene']})",
            what="human genes",
            pass_instead="Pass the official symbol of the one you mean.",
        )
        self._note_resolution(gene_name, gene["symbol"])
        return gene["symbol"], str(gene["entrezgene"])

    def get_entrez_ids(self, gene_names):
        """Entrez id of each gene, None for a name that is not one gene's.

        Why a name was refused is kept in ``self._refusals``.
        """
        entrez_ids = []
        for gene_name in gene_names:
            try:
                entrez_ids.append(self._gene_named(gene_name)[1])
            except NotOneRecord as error:
                self._refusals.append(str(error))
                entrez_ids.append(None)
        return entrez_ids

    def _unknown_context_error(self, tissue):
        """Say that HumanBase has no such context, and name the nearest it has.

        HumanBase answers an unrecognised slug with HTTP 404 and no hint about
        the vocabulary, which was passed on as "the API may be temporarily
        unavailable or the tissue may not be supported" -- an outage and a
        misspelling in one sentence, with no way to tell them apart and nothing
        to try next. The catalogue is one request and names every context.
        """
        slug = self._last_retrieval_metadata.get("context_slug_requested", tissue)
        version = self._last_retrieval_metadata.get("giant_version", "v1")
        message = (
            f"HumanBase has no integrated network for '{slug}'"
            + (f" (asked as '{tissue}')" if slug != str(tissue).lower() else "")
            + ". It answered HTTP 404, which means the context name is not one "
            "it uses -- not that these genes have no interactions and not that "
            "the service is down."
        )
        slugs = humanbase_contexts(version)
        if slugs is None:
            self._last_retrieval_metadata["context_catalogue"] = "not retrieved"
            return (
                f"{message} HumanBase's own list of contexts could not be read "
                "just now to suggest the right name."
            )
        self._last_retrieval_metadata["context_count"] = len(slugs)
        candidates = similar_contexts(slug, slugs)
        if candidates:
            self._last_retrieval_metadata["context_suggestions"] = candidates
            return (
                f"{message} HumanBase has {len(slugs)} contexts "
                f"(giant_version={version}); the closest to this name are: "
                f"{', '.join(candidates)}."
            )
        return (
            f"{message} None of HumanBase's {len(slugs)} context names "
            f"(giant_version={version}) resembles it; they are slugs such as "
            "'brain', 'mammary-gland', 'kidney-cortex' and 'blood'."
        )

    def humanbase_ppi_retrieve(self, genes, tissue, max_node=10, interaction=None):
        """
        Retrieve protein-protein interactions and biological processes from HumanBase.

        Parameters
            genes (list): List of gene names to analyze.
            tissue (str): Tissue type for tissue-specific interactions.
            max_node (int): Number of additional neighboring genes to retrieve.
            interaction (str): Specific interaction type to filter by.

        Returns
            tuple: (NetworkX Graph of interactions, list of biological processes)
        """
        requested = list(genes)
        self._last_retrieval_metadata = {
            "requested_genes": requested,
            "network_complete": False,
            "edge_evidence_requested": 0,
            "edge_evidence_completed": 0,
            "edge_evidence_failures": [],
            "go_processes_complete": False,
            "evidence_dataset_request_limit": self.EVIDENCE_DATASET_REQUEST_LIMIT,
            "network_neighbor_count_requested": max_node,
            "complete": False,
        }
        try:
            entrez_result = self.get_entrez_ids(genes)
        except (requests.exceptions.RequestException, ValueError, TypeError) as exc:
            self._last_retrieval_metadata["gene_resolution_error"] = str(exc)
            return nx.Graph(), None

        if not isinstance(entrez_result, list):
            self._last_retrieval_metadata["gene_resolution_error"] = (
                "Gene resolution returned an unexpected response type"
            )
            return nx.Graph(), None

        # Filter out None values (genes that could not be resolved)
        self._unresolved = [
            name for name, entrez in zip(requested, entrez_result) if entrez is None
        ]
        genes = [g for g in entrez_result if g is not None]
        self._last_retrieval_metadata["resolved_entrez_ids"] = genes
        if not genes:
            return nx.Graph(), None

        tissue = tissue.replace(" ", "-").replace("_", "-").lower()
        # Map common tissue names to valid HumanBase API slugs
        _TISSUE_ALIASES = {
            "breast": "mammary-gland",
            "prostate": "prostate-gland",
            "kidney": "kidney-cortex",
            "intestine": "small-intestine",
            "bowel": "small-intestine",
            "adipose": "adipose-tissue",
            "fat": "adipose-tissue",
            "skin": "skin-fibroblast",
            "immune": "blood",
            "pbmc": "blood",
        }
        tissue = _TISSUE_ALIASES.get(tissue, tissue)

        # HumanBase API requires giant_version parameter.
        # Slugs ending in "-v3" use giant_version=v3; others use v1.
        giant_version = "v3" if tissue.endswith("-v3") else "v1"

        interaction_types = [
            "co-expression",
            "interaction",
            "protein-domain",
            "sequence-similarity",
            "tf-binding",
            "gsea-microrna-targets",
            "gsea-perturbations",
        ]

        if not interaction or interaction not in interaction_types:
            interaction = "&datatypes=".join(interaction_types)

        gene_id = "&entrez=".join(genes)
        expected_max_nodes = len(set(genes)) + max_node
        self._last_retrieval_metadata["network_expected_max_nodes"] = expected_max_nodes
        G = nx.Graph()
        bp_collection = None

        network_url = f"https://hb.flatironinstitute.org/api/integrations/{tissue}/network/?giant_version={giant_version}&datatypes={interaction}&entrez={gene_id}&node_size={max_node}"
        edge_type_url = "https://hb.flatironinstitute.org/api/integrations/{tissue}/evidence/?giant_version={giant_version}&limit={limit}&source={source}&target={target}"

        try:
            response = requests.get(network_url, timeout=15)
            if response.status_code == 404:
                self._last_retrieval_metadata["network_error"] = (
                    f"HumanBase returned 404 for tissue '{tissue}'"
                )
                # A context HumanBase does not have is a naming problem, not an
                # outage, and the two were reported as one "may be temporarily
                # unavailable or the tissue may not be supported".
                self._last_retrieval_metadata["network_status_code"] = 404
                self._last_retrieval_metadata["context_slug_requested"] = tissue
                self._last_retrieval_metadata["giant_version"] = giant_version
                return nx.Graph(), None
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("HumanBase network response was not a JSON object")
            self._last_retrieval_metadata["network_complete"] = True

            response_genes = data.get("genes", [])
            response_edges = data.get("edges", [])
            if not isinstance(response_genes, list) or not isinstance(
                response_edges, list
            ):
                raise ValueError("HumanBase network genes/edges were not lists")

            if response_genes:
                G.add_nodes_from(
                    [
                        (
                            g["standard_name"],
                            {"entrez": g["entrez"], "description": g["description"]},
                        )
                        for g in response_genes
                    ]
                )
            self._last_retrieval_metadata["network_nodes_returned"] = len(
                response_genes
            )
            self._last_retrieval_metadata["network_edges_returned"] = len(
                response_edges
            )
            self._last_retrieval_metadata["network_neighbor_count_reached"] = bool(
                len(response_genes) >= expected_max_nodes
            )
            self._last_retrieval_metadata["network_has_more"] = (
                None if len(response_genes) >= expected_max_nodes else False
            )

            if response_edges:
                self._last_retrieval_metadata["edge_evidence_requested"] = len(
                    response_edges
                )
                for edge_index, e in enumerate(response_edges):
                    try:
                        source = response_genes[e["source"]]["standard_name"]
                        target = response_genes[e["target"]]["standard_name"]
                        weight = e["weight"]
                    except (KeyError, IndexError, TypeError) as exc:
                        self._last_retrieval_metadata["edge_evidence_failures"].append(
                            {
                                "edge_index": edge_index,
                                "error": f"Malformed network edge: {exc}",
                            }
                        )
                        continue

                    edge_info = {}
                    evidence_datasets = []
                    evidence_dataset_count = None
                    evidence_datasets_complete = False
                    evidence_error = None
                    try:
                        edge_response = requests.get(
                            edge_type_url.format(
                                tissue=tissue,
                                giant_version=giant_version,
                                limit=self.EVIDENCE_DATASET_REQUEST_LIMIT,
                                source=G.nodes[source]["entrez"],
                                target=G.nodes[target]["entrez"],
                            ),
                            timeout=15,
                        )
                        edge_response.raise_for_status()
                        edge_data = edge_response.json()
                        if not isinstance(edge_data, dict):
                            raise ValueError(
                                "HumanBase evidence response was not a JSON object"
                            )
                        datatypes = edge_data.get("datatypes", [])
                        datasets = edge_data.get("datasets", [])
                        if not isinstance(datatypes, list) or not isinstance(
                            datasets, list
                        ):
                            raise ValueError(
                                "HumanBase evidence datatypes/datasets were not lists"
                            )
                        edge_info = {
                            t.get("title", "unknown"): t.get("weight")
                            for t in datatypes
                            if isinstance(t, dict)
                        }
                        evidence_datasets = datasets
                        evidence_dataset_count = len(datasets)
                        evidence_datasets_complete = bool(
                            evidence_dataset_count < self.EVIDENCE_DATASET_REQUEST_LIMIT
                        )
                        self._last_retrieval_metadata["edge_evidence_completed"] += 1
                    except (requests.exceptions.RequestException, ValueError) as exc:
                        evidence_error = str(exc)
                        self._last_retrieval_metadata["edge_evidence_failures"].append(
                            {"source": source, "target": target, "error": str(exc)}
                        )

                    G.add_edge(
                        source,
                        target,
                        weight=weight,
                        interaction=edge_info,
                        evidence_datasets=evidence_datasets,
                        evidence_dataset_count=evidence_dataset_count,
                        evidence_datasets_complete=evidence_datasets_complete,
                        evidence_error=evidence_error,
                    )

        except (
            requests.exceptions.RequestException,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
        ) as exc:
            self._last_retrieval_metadata["network_error"] = str(exc)
            print(f"Error retrieving PPI data: {exc}", file=sys.stderr, flush=True)

        bp_url = f"https://hb.flatironinstitute.org/api/terms/annotated/?database=gene-ontology-bp&entrez={gene_id}&max_term_size=20"

        try:
            response = requests.get(bp_url, timeout=15)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, list):
                raise ValueError("HumanBase GO response was not a JSON list")
            self._last_retrieval_metadata["go_processes_complete"] = True
            self._last_retrieval_metadata["go_process_count"] = len(data)

            if data:
                bp_collection = [
                    bp_entity.get("title", "")
                    for bp_entity in data
                    if isinstance(bp_entity, dict) and bp_entity.get("title")
                ]
            else:
                print(
                    f"[{genes}] No Gene Ontology Process recorded.",
                    file=sys.stderr,
                    flush=True,
                )

        except (requests.exceptions.RequestException, ValueError, TypeError) as exc:
            self._last_retrieval_metadata["go_processes_error"] = str(exc)
            print(
                f"Error retrieving biological process data: {exc}",
                file=sys.stderr,
                flush=True,
            )

        incomplete_edges = [
            {"source": source, "target": target}
            for source, target, edge_data in G.edges(data=True)
            if not edge_data.get("evidence_datasets_complete", False)
        ]
        self._last_retrieval_metadata["edge_evidence_incomplete"] = incomplete_edges

        self._last_retrieval_metadata["requested_scope_complete"] = bool(
            self._last_retrieval_metadata.get("network_complete")
            and self._last_retrieval_metadata.get("go_processes_complete")
            and not self._last_retrieval_metadata.get("edge_evidence_failures")
            and all(
                data.get("evidence_datasets_complete", False)
                for _, _, data in G.edges(data=True)
            )
        )
        self._last_retrieval_metadata["complete"] = bool(
            self._last_retrieval_metadata["requested_scope_complete"]
            and self._last_retrieval_metadata.get("network_has_more") is False
        )

        return G, bp_collection

    def _convert_to_string(self, graph, bp_collection, original_genes, tissue):
        """
        Convert NetworkX graph and biological processes to string representation.

        Parameters
            graph (networkx.Graph): The network graph.
            bp_collection (list): List of biological processes.
            original_genes (list): Original gene list provided by user.
            tissue (str): Tissue type used for analysis.

        Returns
            str: Comprehensive string representation of the network data.
        """
        output = []

        # Header information
        output.append("🧬 HUMANBASE PROTEIN-PROTEIN INTERACTION NETWORK")
        output.append("=" * 50)
        output.append(f"Query Genes: {', '.join(original_genes)}")
        substitutions = [
            f"{requested} -> {symbol}"
            for requested, symbol in sorted(self._resolutions.items())
            if symbol.upper() != requested.upper()
        ]
        if substitutions:
            # Without this line the network silently belongs to another gene.
            output.append(f"Resolved To: {', '.join(substitutions)}")
        output.append(f"Tissue: {tissue.capitalize()}")
        output.append(f"Analysis Date: {self._get_current_timestamp()}")
        output.append("")

        # Network summary
        num_nodes = graph.number_of_nodes()
        num_edges = graph.number_of_edges()

        output.append("📊 NETWORK SUMMARY")
        output.append("-" * 20)
        output.append(f"Total Proteins: {num_nodes}")
        output.append(f"Total Interactions: {num_edges}")

        output.append("")

        # Node information
        if num_nodes > 0:
            output.append("🔗 PROTEIN NODES")
            output.append("-" * 15)
            for i, (node, data) in enumerate(graph.nodes(data=True), 1):
                entrez_id = data.get("entrez", "N/A")
                description = data.get("description", "No description available")
                degree = graph.degree(node)
                output.append(f"{i:2d}. {node} (Entrez: {entrez_id})")
                output.append(f"    Description: {description}")
                output.append(f"    Connections: {degree}")
                output.append("")

        # Edge information
        if num_edges > 0:
            output.append("⚡ PROTEIN INTERACTIONS")
            output.append("-" * 22)
            for i, (source, target, data) in enumerate(graph.edges(data=True), 1):
                weight = data.get("weight", "N/A")
                interaction_info = data.get("interaction", {})
                dataset_count = data.get("evidence_dataset_count")
                datasets_complete = data.get("evidence_datasets_complete", False)
                evidence_error = data.get("evidence_error")

                output.append(f"{i:2d}. {source} ↔ {target}")
                output.append(f"    Weight: {weight}")

                if interaction_info:
                    output.append("    Evidence Types:")
                    for evidence_type, evidence_weight in interaction_info.items():
                        output.append(f"      • {evidence_type}: {evidence_weight}")
                else:
                    output.append(
                        "    Evidence Types: No detailed information available"
                    )
                if dataset_count is not None:
                    completeness = "complete" if datasets_complete else "at least"
                    output.append(
                        f"    Evidence Datasets: {completeness} {dataset_count}"
                    )
                    # The datasets were fetched and counted and then thrown
                    # away: 479 records for TP53-MDM2, each with the database
                    # it is (IntAct), the kind of evidence it provides and the
                    # posterior it contributed. "479" does not say which
                    # experiments support the interaction, which is what
                    # evidence means. The strongest are named, by posterior.
                    named = _top_evidence_datasets(
                        data.get("evidence_datasets"), EVIDENCE_DATASETS_NAMED
                    )
                    for dataset in named:
                        bits = [dataset["title"] or dataset["identifier"] or "?"]
                        if dataset["evidence_type"]:
                            bits.append(f"({dataset['evidence_type']})")
                        if dataset["posterior"] is not None:
                            bits.append(f"posterior {dataset['posterior']:.3f}")
                        output.append("      • " + " ".join(bits))
                    if dataset_count > len(named):
                        output.append(
                            f"      ... {dataset_count - len(named)} more, "
                            "ordered by posterior"
                        )
                if evidence_error:
                    output.append(f"    Evidence Retrieval Error: {evidence_error}")
                output.append("")

        # Biological processes
        if bp_collection:
            output.append("🧬 ASSOCIATED BIOLOGICAL PROCESSES")
            output.append("-" * 35)
            output.append(f"Total Processes: {len(bp_collection)}")
            output.append("")

            for i, process in enumerate(bp_collection, 1):
                output.append(f"{i:2d}. {process}")
            output.append("")
        else:
            output.append("🧬 ASSOCIATED BIOLOGICAL PROCESSES")
            output.append("-" * 35)
            output.append("No biological processes found for this gene set.")
            output.append("")

        # Network analysis summary
        if num_nodes > 1:
            output.append("📈 NETWORK ANALYSIS")
            output.append("-" * 18)

            # HumanBase returns a weighted graph in which every pair is joined,
            # so degree, density, diameter, path length and clustering are the
            # same numbers for every query (1.000 / 1 / 1.00) and say nothing
            # about the biology. Rank on the confidence weights instead, which
            # is the part that actually varies.
            if num_nodes > 0:
                strengths = [
                    (
                        node,
                        sum(
                            data.get("weight", 0.0)
                            for _, _, data in graph.edges(node, data=True)
                        ),
                    )
                    for node in graph.nodes()
                ]
                strengths.sort(key=lambda item: item[1], reverse=True)

                output.append("Most Strongly Connected Proteins (summed confidence):")
                for i, (node, strength) in enumerate(strengths[:5], 1):
                    output.append(f"  {i}. {node}: {strength:.2f}")
                output.append("")

            weights = [data.get("weight", 0.0) for _, _, data in graph.edges(data=True)]
            if weights:
                output.append(
                    f"Interaction Confidence: mean {sum(weights) / len(weights):.3f}, "
                    f"max {max(weights):.3f}, min {min(weights):.3f}"
                )
                strong = sum(1 for weight in weights if weight >= 0.5)
                output.append(
                    f"High-confidence Interactions (weight >= 0.5): {strong} of {len(weights)}"
                )

            output.append("")

        # Footer
        output.append("📝 NOTES")
        output.append("-" * 8)
        output.append(
            "• Interaction weights represent confidence scores from HumanBase"
        )
        output.append("• Evidence types indicate the source of interaction data")
        if self._last_retrieval_metadata.get("edge_evidence_incomplete"):
            output.append(
                "• One or more evidence dataset lists are incomplete; inspect response metadata"
            )
        output.append(
            "• Biological processes are derived from Gene Ontology annotations"
        )
        output.append(
            "• Network analysis metrics help understand protein relationship patterns"
        )

        return "\n".join(output)

    def _get_current_timestamp(self):
        """Get current timestamp for the report."""
        from datetime import datetime

        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
