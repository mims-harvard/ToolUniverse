"""MSigDB (Molecular Signatures Database) tool — access 33,000+ gene sets.

Covers GTRD TF targets, miRDB miRNA targets, oncogenic signatures,
hallmark gene sets, GO terms, KEGG pathways, and more.

API: https://www.gsea-msigdb.org/gsea/msigdb/ (no authentication required)
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List

from .base_tool import BaseTool
from .species_forms import OneOf, species_params
from .tool_registry import register_tool


MSIGDB_BASE = "https://www.gsea-msigdb.org/gsea/msigdb"


@register_tool("MSigDBTool")
class MSigDBTool(BaseTool):
    """Query MSigDB gene sets — TF targets, miRNA targets, oncogenic signatures, and more."""

    def __init__(self, tool_config: Dict[str, Any], **kwargs):
        super().__init__(tool_config)
        self.name_prefix = tool_config.get("fields", {}).get("name_prefix", "")
        self.operation = tool_config.get("fields", {}).get("operation", "get_gene_set")

    @species_params(species=OneOf({"human": "human", "mouse": "mouse"}, "auto"))
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation", self.operation)

        if operation == "get_gene_set":
            return self._get_gene_set(arguments)
        elif operation == "get_record":
            return self._get_record(arguments)
        elif operation == "check_gene_in_set":
            return self._check_gene_in_set(arguments)
        elif operation == "search_gene_sets":
            return self._search_gene_sets(arguments)
        else:
            return {"status": "error", "error": f"Unknown operation: {operation}"}

    def _fetch_geneset(
        self, gene_set_name: str, species: str, not_json: List[str] | None = None
    ) -> Dict[str, Any] | None:
        """Fetch one gene set from a species-specific MSigDB endpoint.

        Returns the parsed ``{name: info}`` payload, or None when that endpoint
        does not serve the set. MSigDB answers an unknown name with HTTP 400 or an
        HTML error page, so both mean "not here" -- not a transport error.

        A body that is not JSON is the weaker of the two signals: it is also what
        an outage or maintenance page looks like. Each species that answered that
        way is appended to ``not_json``, so a caller whose every endpoint answered
        with a page can say so instead of reporting a missing gene set.
        """
        url = (
            f"{MSIGDB_BASE}/{species}/download_geneset.jsp"
            f"?geneSetName={urllib.parse.quote(gene_set_name)}&fileType=json"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "ToolUniverse/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):  # redirected to an error page: not here
                return None
            raise
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            if not_json is not None:
                not_json.append(species)
            return None
        return data or None

    @staticmethod
    def _page_instead_of_json(
        gene_set_name: str, tried: List[str], not_json: List[str]
    ) -> Dict[str, Any] | None:
        """The error for 'no endpoint answered with JSON at all', else None.

        Without it an outage was reported as "Gene set X not found in MSigDB",
        a negative stated as fact about the data rather than about the service.
        """
        if not not_json or len(set(not_json)) < len(set(tried)):
            return None
        return {
            "status": "error",
            "error": (
                f"MSigDB answered for {gene_set_name!r} with a page that is not "
                f"JSON from every endpoint asked ({'/'.join(tried)}), so the "
                "service looks to be failing; whether it has the set is unknown."
            ),
        }

    def _get_record(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """MSigDB's own record of a gene set, from the collection of the species."""
        name = arguments.get("geneSetName") or arguments.get("pathway_name") or ""
        name = self.name_prefix + str(name).strip().removeprefix(self.name_prefix)
        species = arguments.get("species") or "auto"
        tried = ["human", "mouse"] if species == "auto" else [species]
        not_json: List[str] = []
        try:
            for one in tried:
                data = self._fetch_geneset(name, one, not_json)
                if data:
                    return {
                        "status": "success",
                        "data": data,
                        "metadata": {"species": one},
                        "url": f"{MSIGDB_BASE}/{one}/geneset/{name}.html",
                    }
        except Exception as e:
            return {"status": "error", "error": f"MSigDB: {str(e)[:200]}"}
        failing = self._page_instead_of_json(name, tried, not_json)
        if failing:
            return failing
        return {
            "status": "error",
            "error": f"Gene set {name!r} not found in MSigDB ({'/'.join(tried)})",
        }

    def _get_gene_set(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch a gene set by exact name.

        MSigDB serves human (H/C1-C8) and mouse (MH/M1-M8, e.g. the ``MP_*``
        mammalian-phenotype sets) from separate endpoints. ``species`` selects
        one explicitly; the default "auto" tries human then mouse, so mouse-only
        sets resolve instead of failing with a JSON decode error.
        """
        gene_set_name = arguments.get("gene_set_name", "").strip()
        if not gene_set_name:
            return {"status": "error", "error": "gene_set_name is required"}

        species = (arguments.get("species") or "auto").strip().lower()
        if species in ("human", "mouse"):
            order = [species]
        else:
            order = ["human", "mouse"]

        try:
            data = None
            matched = None
            not_json: List[str] = []
            for sp in order:
                data = self._fetch_geneset(gene_set_name, sp, not_json)
                if data:
                    matched = sp
                    break

            if not data:
                failing = self._page_instead_of_json(gene_set_name, order, not_json)
                if failing:
                    return failing
                tried = "/".join(order)
                return {
                    "status": "error",
                    "error": (
                        f"Gene set '{gene_set_name}' not found in MSigDB "
                        f"({tried} collections)"
                    ),
                }

            # Data is {gene_set_name: {info}}
            info = list(data.values())[0] if data else {}
            genes = info.get("geneSymbols", [])

            return {
                "status": "success",
                "data": {
                    "gene_set_name": gene_set_name,
                    "species": matched,
                    "systematic_name": info.get("systematicName", ""),
                    "collection": info.get("collection", ""),
                    "pmid": info.get("pmid", ""),
                    "num_genes": len(genes),
                    "genes": genes,
                    "description": info.get(
                        "briefDescription", info.get("exactSource", "")
                    ),
                    # msigdbURL is the canonical, gene-set-specific page on the
                    # MSigDB site and is present on every record. It was
                    # dropped while externalDetailsURL was surfaced, yet that
                    # field is frequently empty or a generic source homepage
                    # (e.g. ZNF549_TARGET_GENES carries only
                    # "http://gtrd.biouml.org/", not the set's own page), so a
                    # caller saw no resolvable link to the set itself.
                    "msigdb_url": info.get("msigdbURL", ""),
                    "external_url": info.get("externalDetailsURL", []),
                },
            }
        except urllib.error.HTTPError as e:
            return {"status": "error", "error": f"HTTP {e.code}: {gene_set_name}"}
        except Exception as e:
            return {"status": "error", "error": f"MSigDB: {str(e)[:200]}"}

    def _check_gene_in_set(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Check if a gene is in a specific gene set."""
        gene_set_name = arguments.get("gene_set_name", "").strip()
        gene = arguments.get("gene", "").strip().upper()

        if not gene_set_name or not gene:
            return {
                "status": "error",
                "error": "Both 'gene_set_name' and 'gene' are required",
            }

        result = self._get_gene_set(
            {"gene_set_name": gene_set_name, "species": arguments.get("species")}
        )
        if result.get("status") != "success":
            return result

        genes = result["data"]["genes"]
        genes_upper = [g.upper() for g in genes]
        found = gene in genes_upper

        return {
            "status": "success",
            "data": {
                "gene_set_name": gene_set_name,
                "species": result["data"].get("species"),
                "gene": gene,
                "is_member": found,
                "total_genes_in_set": len(genes),
            },
        }

    def _search_gene_sets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for gene sets by name pattern."""
        query = arguments.get("query", "").strip()
        if not query:
            return {"status": "error", "error": "query is required"}

        # Try exact match first
        result = self._get_gene_set({"gene_set_name": query})
        if result.get("status") == "success":
            return {
                "status": "success",
                "data": {
                    "query": query,
                    "matches": [
                        {
                            "name": query,
                            "collection": result["data"]["collection"],
                            "num_genes": result["data"]["num_genes"],
                        }
                    ],
                },
            }

        # Try common name patterns
        candidates = self._generate_candidates(query)
        matches = []
        for candidate in candidates[:5]:
            r = self._get_gene_set({"gene_set_name": candidate})
            if r.get("status") == "success":
                matches.append(
                    {
                        "name": candidate,
                        "collection": r["data"]["collection"],
                        "num_genes": r["data"]["num_genes"],
                    }
                )

        if matches:
            return {"status": "success", "data": {"query": query, "matches": matches}}

        return {
            "status": "error",
            "error": f"No gene sets found matching '{query}'",
        }

    def _generate_candidates(self, query: str) -> List[str]:
        """Generate candidate gene set names from a query."""
        q = query.strip()
        candidates = [q]
        # GTRD TF targets: "ZNF549" → "ZNF549_TARGET_GENES"
        candidates.append(f"{q}_TARGET_GENES")
        # miRDB targets: "MIR675_3P" → "MIR675_3P_TARGET_GENES"
        candidates.append(f"{q}_TARGET_GENES")
        # With prefix: "hsa-miR-675-3p" → "MIR675_3P"
        if q.startswith("hsa-"):
            normalized = (
                q.replace("hsa-", "").replace("-", "_").replace("miR", "MIR").upper()
            )
            candidates.append(normalized)
            candidates.append(f"{normalized}_TARGET_GENES")
        return candidates
