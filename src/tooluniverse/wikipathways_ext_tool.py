# wikipathways_ext_tool.py
"""WikiPathways Extended tool — backed by the SPARQL endpoint.

The legacy webservice.wikipathways.org REST API (getXrefList,
findPathwaysByXref) was deprecated; this tool now talks to
sparql.wikipathways.org which is the current public access path. The
envelope shape and parameter names are unchanged.
"""

import json
from typing import Any, Dict
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .base_tool import BaseTool
from .species_forms import SCIENTIFIC, species_params


SPARQL_ENDPOINT = "https://sparql.wikipathways.org/sparql"
_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36 ToolUniverse/WikiPathways"
)

# Legacy single-letter codes accepted by the old getXrefList endpoint.
# Map them to the BridgeDB datasource URIs that the SPARQL store uses
# inside `dc:source`.
CODE_TO_NAME = {
    "H": "HGNC Symbol",
    "En": "Ensembl",
    "S": "UniProt",
    "L": "Entrez Gene",
    "Ce": "ChEBI",
}
# SPARQL store uses BridgeDB-style source strings; keep the friendly
# substring match flexible so we accept both URI-form and short-form sources.
_CODE_TO_SOURCE_SUBSTR = {
    "H": "HGNC",
    "En": "Ensembl",
    "S": "Uniprot",
    "L": "Entrez Gene",
    "Ce": "ChEBI",
}


def _sparql(query: str, timeout: int = 30) -> Dict[str, Any]:
    body = urlencode({"query": query, "format": "json"}).encode()
    req = Request(
        SPARQL_ENDPOINT,
        data=body,
        method="POST",
        headers={
            "User-Agent": _BROWSER_UA,
            "Accept": "application/sparql-results+json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def _val(binding: Dict[str, Any], key: str) -> str:
    return (binding.get(key) or {}).get("value", "")


def _sparql_literal(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def _validated_int(arguments, name, default, minimum=0, maximum=None):
    value = arguments.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int):
        return None, f"{name} must be an integer"
    if value < minimum:
        return None, f"{name} must be at least {minimum}"
    if maximum is not None and value > maximum:
        return None, f"{name} must be at most {maximum}"
    return value, None


def _pathway_exists(pathway_id: str, timeout: int = 30) -> bool:
    """Whether the SPARQL store holds a pathway with this WPID."""
    identifier_uri = f"https://identifiers.org/wikipathways/{pathway_id}"
    ask = (
        "PREFIX dc: <http://purl.org/dc/elements/1.1/>\n"
        f"ASK {{ ?pathway dc:identifier <{identifier_uri}> }}"
    )
    return bool(_sparql(ask, timeout=timeout).get("boolean"))


def _unknown_pathway_error(pathway_id: str, what: str) -> Dict[str, Any]:
    return {
        "status": "error",
        "error": (
            f"WikiPathways has no pathway '{pathway_id}': the SPARQL dataset holds no "
            f"pathway with that identifier, so this is a wrong or retired WPID rather "
            f"than a pathway with no {what}. Find the identifier with "
            "WikiPathways_search or WikiPathways_find_pathways_by_gene."
        ),
    }


def _wpid_from_uri(uri: str) -> str:
    tail = uri.rstrip("/").rsplit("/", 1)[-1]
    return tail.split("_", 1)[0]


def _resolve_pathway_id(arguments: Dict[str, Any]) -> str:
    """`pathway_id`, normalized, accepting `wpid` as an alias.

    WikiPathways_get_pathway (the sibling tool in wikipathways_tool.py) names
    this parameter `wpid`; accept it here too so a caller who just used that
    tool doesn't hit a validation error switching to this one.
    """
    return (
        (arguments.get("pathway_id") or arguments.get("wpid") or "")
        .upper()
        .replace('"', "")
    )


class WikiPathwaysExtTool(BaseTool):
    """WikiPathways extended endpoints via SPARQL."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "get_pathway_genes")

    @species_params(species=SCIENTIFIC(dog="Canis familiaris"))
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            if self.endpoint == "get_pathway_genes":
                return self._get_pathway_genes(arguments)
            if self.endpoint == "find_pathways_by_gene":
                return self._find_pathways_by_gene(arguments)
            if self.endpoint == "get_pathway_metabolites":
                return self._get_pathway_metabolites(arguments)
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}
        except Exception as e:  # noqa: BLE001
            return {
                "status": "error",
                "error": f"Unexpected error querying WikiPathways: {e}",
            }

    def _get_pathway_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        pathway_id = _resolve_pathway_id(arguments)
        if not pathway_id:
            return {
                "status": "error",
                "error": "pathway_id parameter is required (e.g., 'WP254')",
            }

        # `code` used to default to "H" (HGNC), but WikiPathways' RDF store
        # annotates gene products with the database they were drawn from, and
        # HGNC is rare there -- WP254's 87 gene products are sourced from
        # Entrez Gene (84) and Ensembl (3), none from HGNC. The default filter
        # therefore matched nothing and the tool reported "0 genes" for its own
        # documented 88-gene example. `code` is now an optional filter.
        code = arguments.get("code")
        id_type_name = CODE_TO_NAME.get(code, code) if code else "All sources"

        source_filter = ""
        if code:
            source_substr = _CODE_TO_SOURCE_SUBSTR.get(code, code)
            # Case-insensitive: the store writes "UniProtKB", not "Uniprot".
            source_filter = (
                f'\n  FILTER(CONTAINS(LCASE(STR(?src)), "{source_substr.lower()}"))'
            )

        identifier_uri = f"https://identifiers.org/wikipathways/{pathway_id}"
        sparql = f"""
PREFIX wp: <http://vocabularies.wikipathways.org/wp#>
PREFIX dc: <http://purl.org/dc/elements/1.1/>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT DISTINCT ?gene ?gene_label ?id ?src WHERE {{
  ?gene dcterms:isPartOf ?pathway ;
        a wp:GeneProduct ;
        rdfs:label ?gene_label ;
        dc:source ?src .
  OPTIONAL {{ ?gene dc:identifier ?id . }}
  ?pathway dc:identifier <{identifier_uri}> .{source_filter}
}} LIMIT 2000
"""
        data = _sparql(sparql, timeout=self.timeout)
        # One gene product carries several rdfs:label aliases, so counting
        # labels overstated the gene set -- WP254 read as 134 genes against 87
        # actual gene products. Count the nodes instead. The aliases are not
        # reliable enough to pick a single symbol from (WikiPathways attaches
        # "PIK3CA" to the AKT1 node among others), so every label is reported
        # rather than one being guessed at.
        #
        # Each gene node also carries dc:identifier (the actual cross-reference,
        # e.g. https://identifiers.org/ncbigene/317 for APAF1) and dc:source
        # (the database that identifier is in, e.g. "Entrez Gene"). Both were
        # dropped: gene_products carried only the RDF node URI and the symbol
        # labels, so a caller could not map the pathway's genes to Entrez /
        # Ensembl / UniProt ids for downstream enrichment or network work.
        # dc:identifier is OPTIONAL so a node missing it is not dropped from the
        # count; dc:source stays required exactly as before, so the gene set is
        # unchanged.
        labels_by_gene: Dict[str, set] = {}
        xref_by_gene: Dict[str, Dict[str, str]] = {}
        for binding in data.get("results", {}).get("bindings", []):
            gene_uri = _val(binding, "gene")
            label = _val(binding, "gene_label")
            if not gene_uri or not label:
                continue
            labels_by_gene.setdefault(gene_uri, set()).add(label)
            xref = xref_by_gene.setdefault(gene_uri, {"xref_id": "", "source": ""})
            if not xref["xref_id"]:
                xref["xref_id"] = _val(binding, "id")
            if not xref["source"]:
                xref["source"] = _val(binding, "src")

        # An unknown WPID matches nothing and used to be reported as a curated
        # pathway with "gene_count": 0 -- indistinguishable from a real pathway
        # whose gene products are all filtered out by `code`, and from a
        # metabolite-only pathway. The sibling WikiPathways_get_pathway errors
        # on an identifier the store does not hold; this one did not. One extra
        # ASK query settles it, and only when the answer is empty.
        if not labels_by_gene and not _pathway_exists(pathway_id, self.timeout):
            return _unknown_pathway_error(pathway_id, "gene products")

        symbols = sorted({lbl for labels in labels_by_gene.values() for lbl in labels})
        gene_products = [
            {
                "identifier": uri,
                "xref_id": xref_by_gene.get(uri, {}).get("xref_id") or None,
                "source": xref_by_gene.get(uri, {}).get("source") or None,
                "labels": sorted(labels),
            }
            for uri, labels in sorted(labels_by_gene.items())
        ]
        return {
            "status": "success",
            "data": {
                "pathway_id": pathway_id,
                "gene_count": len(labels_by_gene),
                "label_count": len(symbols),
                "identifier_type": id_type_name,
                "genes": symbols,
                "gene_products": gene_products,
            },
            "metadata": {
                "source": "WikiPathways SPARQL",
                "pathway_id": pathway_id,
                "code": code,
            },
        }

    def _get_pathway_metabolites(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Return the metabolite/compound participants of a WikiPathways pathway.

        Selects nodes typed `a wp:Metabolite` that are part of the given
        pathway, returning each distinct metabolite with its canonical
        identifier (HMDB / ChEBI / KEGG / etc.), its `dc:source` datasource,
        and a representative label. For a metabolic pathway these compounds are
        the central entities (unlike get_pathway_genes which returns only gene
        products).
        """
        pathway_id = _resolve_pathway_id(arguments)
        if not pathway_id:
            return {
                "status": "error",
                "error": "pathway_id parameter is required (e.g., 'WP534')",
            }

        identifier_uri = f"https://identifiers.org/wikipathways/{pathway_id}"
        sparql = f"""
PREFIX wp: <http://vocabularies.wikipathways.org/wp#>
PREFIX dc: <http://purl.org/dc/elements/1.1/>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT DISTINCT ?metabolite ?label ?identifier ?source WHERE {{
  ?metabolite dcterms:isPartOf ?pathway ;
        a wp:Metabolite ;
        rdfs:label ?label ;
        dc:identifier ?identifier ;
        dc:source ?source .
  ?pathway dc:identifier <{identifier_uri}> .
}} LIMIT 1000
"""
        data = _sparql(sparql, timeout=self.timeout)
        bindings = data.get("results", {}).get("bindings", [])

        # Collapse rows to one entry per distinct metabolite node. The SPARQL
        # store emits a separate row per rdfs:label alias; collect all aliases
        # then pick the most descriptive one (prefer a real name with a
        # lowercase letter over an all-caps abbreviation; then prefer longer).
        by_node: Dict[str, Dict[str, Any]] = {}
        for b in bindings:
            node = _val(b, "metabolite")
            if not node:
                continue
            label = _val(b, "label")
            entry = by_node.get(node)
            if entry is None:
                by_node[node] = {
                    "identifier": _val(b, "identifier"),
                    "source": _val(b, "source"),
                    "labels": [label] if label else [],
                    "node": node,
                }
            elif label:
                entry["labels"].append(label)

        def _best_label(labels: list) -> str:
            if not labels:
                return ""
            # Prefer labels containing a lowercase letter (descriptive names)
            # over all-caps abbreviations; among those, prefer the longest.
            return sorted(
                labels,
                key=lambda s: (any(c.islower() for c in s), len(s)),
                reverse=True,
            )[0]

        metabolites = []
        for entry in by_node.values():
            metabolites.append(
                {
                    "identifier": entry["identifier"],
                    "source": entry["source"],
                    "label": _best_label(entry["labels"]),
                    "node": entry["node"],
                }
            )

        metabolites.sort(key=lambda e: (e["label"] or "").lower())

        # Same as get_pathway_genes: a wrong WPID matched nothing and came back
        # as a pathway with "metabolite_count": 0, which is also what a real
        # gene-only pathway returns.
        if not metabolites and not _pathway_exists(pathway_id, self.timeout):
            return _unknown_pathway_error(pathway_id, "metabolites")

        return {
            "status": "success",
            "data": {
                "pathway_id": pathway_id,
                "metabolite_count": len(metabolites),
                "metabolites": metabolites,
            },
            "metadata": {
                "source": "WikiPathways SPARQL",
                "pathway_id": pathway_id,
            },
        }

    def _find_pathways_by_gene(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        raw_gene = arguments.get("gene")
        if not isinstance(raw_gene, str) or not raw_gene.strip():
            return {
                "status": "error",
                "error": "gene parameter is required (e.g., 'TP53', 'BRCA1')",
            }
        gene = raw_gene.strip()

        species = arguments.get("species", "Homo sapiens")
        if species is not None and (
            not isinstance(species, str) or not species.strip()
        ):
            return {"status": "error", "error": "species must be a non-empty string"}
        if species is not None:
            species = species.strip()
        limit, error = _validated_int(arguments, "limit", 50, 1, 100)
        if error:
            return {"status": "error", "error": error}
        offset, error = _validated_int(arguments, "offset", 0, 0)
        if error:
            return {"status": "error", "error": error}

        organism_filter = (
            f'  FILTER(LCASE(STR(?organism)) = "{_sparql_literal(species.lower())}")'
            if species
            else ""
        )
        escaped_gene = _sparql_literal(gene)

        sparql = f"""
PREFIX wp: <http://vocabularies.wikipathways.org/wp#>
PREFIX dc: <http://purl.org/dc/elements/1.1/>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT DISTINCT ?pathway ?title ?organism WHERE {{
  ?gene dcterms:isPartOf ?pathway ;
        a wp:GeneProduct ;
        rdfs:label "{escaped_gene}" .
  ?pathway a wp:Pathway ;
           dc:title ?title ;
           wp:organismName ?organism .
{organism_filter}
}}
ORDER BY LCASE(STR(?title)) STR(?pathway)
LIMIT {limit + 1}
OFFSET {offset}
"""
        count_sparql = f"""
PREFIX wp: <http://vocabularies.wikipathways.org/wp#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT (COUNT(DISTINCT ?pathway) AS ?total) WHERE {{
  ?gene dcterms:isPartOf ?pathway ;
        a wp:GeneProduct ;
        rdfs:label "{escaped_gene}" .
  ?pathway a wp:Pathway ;
           wp:organismName ?organism .
{organism_filter}
}}
"""
        data = _sparql(sparql, timeout=self.timeout)
        counts = _sparql(count_sparql, timeout=self.timeout)
        all_bindings = data.get("results", {}).get("bindings", [])
        count_bindings = counts.get("results", {}).get("bindings", [])
        if not count_bindings:
            return {
                "status": "error",
                "error": "WikiPathways SPARQL did not return an exact pathway count",
            }
        try:
            total = int(_val(count_bindings[0], "total"))
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": "WikiPathways SPARQL returned an invalid pathway count",
            }
        bindings = all_bindings[:limit]
        seen = set()
        pathways = []
        for b in bindings:
            uri = _val(b, "pathway")
            pid = _wpid_from_uri(uri)
            if pid in seen:
                continue
            seen.add(pid)
            pathways.append(
                {
                    "id": pid,
                    "name": _val(b, "title"),
                    "species": _val(b, "organism"),
                    "url": uri,
                }
            )

        pagination_stalled = offset < total and not pathways
        has_more = offset + len(pathways) < total and not pagination_stalled

        return {
            "status": "success",
            "data": {
                "gene": gene,
                "total_pathways": total,
                "returned": len(pathways),
                "pathways": pathways,
            },
            "metadata": {
                "source": "WikiPathways SPARQL",
                "gene": gene,
                "species": species,
                "total_pathways": total,
                "total_pathways_is_exact": True,
                "returned": len(pathways),
                "limit": limit,
                "offset": offset,
                "has_more": has_more,
                "next_offset": (offset + len(pathways) if has_more else None),
                "pagination_stalled": pagination_stalled,
                "complete": not has_more and not pagination_stalled,
            },
        }
