"""
Bioregistry API tool for ToolUniverse.

Bioregistry is a community-curated meta-registry of biological databases,
ontologies, and other resources. It provides a unified way to resolve
identifiers across 2600+ databases.

API: https://bioregistry.io/apidocs/
No authentication required.
"""

import requests
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any
from .base_tool import BaseTool
from .http_utils import quote_value
from .tool_registry import register_tool

BIOREGISTRY_API_URL = "https://bioregistry.io/api"


@register_tool("BioregistryTool")
class BioregistryTool(BaseTool):
    """
    Tool for querying the Bioregistry meta-registry.

    Provides:
    - Identifier resolution across 2600+ databases
    - Registry metadata (prefix, name, pattern, providers)
    - Search across all registered resources
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout: int = tool_config.get("timeout", 30)
        self.parameter = tool_config.get("parameter", {})

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute Bioregistry API call based on operation type."""
        operation = arguments.get("operation", "")
        if not operation:
            operation = self.get_schema_const_operation()

        if operation == "resolve_reference":
            return self._resolve_reference(arguments)
        elif operation == "get_registry":
            return self._get_registry(arguments)
        elif operation == "get_prefix_mappings":
            return self._get_prefix_mappings(arguments)
        elif operation == "search_registries":
            return self._search_registries(arguments)
        else:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}. Supported: resolve_reference, get_registry, get_prefix_mappings, search_registries",
            }

    def _resolve_reference(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Resolve a compact identifier (prefix:id) to provider URLs."""
        prefix = arguments.get("prefix", "")
        identifier = arguments.get("identifier", "")
        if not prefix or not identifier:
            return {
                "status": "error",
                "error": "Both 'prefix' and 'identifier' are required (e.g., prefix='uniprot', identifier='P04637')",
            }
        # ChEBI, GO, DOID and the other "banana" prefixes write the prefix into
        # the identifier itself, so the standard CURIE is 'CHEBI:15377'. Passed
        # through whole it becomes chebi:CHEBI:15377, which Bioregistry refuses
        # ("invalid prefix: chebi:CHEBI") even though chebi:15377 resolves.
        if isinstance(identifier, str) and identifier.lower().startswith(
            f"{str(prefix).lower()}:"
        ):
            remainder = identifier[len(str(prefix)) + 1 :].strip()
            if remainder:
                identifier = remainder
        try:
            url = f"{BIOREGISTRY_API_URL}/reference/{prefix}:{quote_value(identifier)}"
            resp = requests.get(url, timeout=self.timeout)
            if resp.status_code != 200:
                # Bioregistry says exactly why it refused, and the two reasons
                # are different repairs: "invalid prefix: chebi:CHEBI" means the
                # identifier was passed with its prefix already attached, while
                # "invalid identifier: chebi:notanid for pattern ^\d+$" means
                # the identifier belongs to another namespace. Dropping the
                # reason left the caller a bare HTTP code to guess from.
                detail = ""
                try:
                    body = resp.json()
                    if isinstance(body, dict):
                        detail = str(body.get("detail") or "")
                except ValueError:
                    detail = ""
                error = (
                    f"HTTP {resp.status_code}: Could not resolve {prefix}:{identifier}"
                )
                result = {"status": "error", "error": error}
                if detail:
                    result["error"] = f"{error} -- Bioregistry: {detail}"
                    result["detail"] = detail
                return result
            data = resp.json()
            providers = data.get("providers", {})
            return {
                "status": "success",
                "data": {
                    "prefix": prefix,
                    "identifier": identifier,
                    "providers": providers,
                    "provider_count": len(providers),
                },
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _get_registry(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get metadata for a specific registry/database by prefix."""
        prefix = arguments.get("prefix", "")
        if not prefix:
            return {
                "status": "error",
                "error": "Parameter 'prefix' is required (e.g., 'uniprot', 'chebi', 'go')",
            }
        try:
            url = f"{BIOREGISTRY_API_URL}/registry/{prefix}"
            resp = requests.get(url, timeout=self.timeout)
            if resp.status_code == 404:
                return {
                    "status": "error",
                    "error": f"Registry prefix '{prefix}' not found. Try search_registries to find the correct prefix.",
                }
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"HTTP {resp.status_code} from Bioregistry",
                }
            data = resp.json()
            result = {
                "prefix": data.get("prefix", prefix),
                "name": data.get("name", ""),
                "description": data.get("description", ""),
                "homepage": data.get("homepage", ""),
                "pattern": data.get("pattern", ""),
                "uri_format": data.get("uri_format", ""),
                "example": data.get("example", ""),
                "keywords": data.get("keywords", []),
            }
            if data.get("synonyms"):
                result["synonyms"] = data["synonyms"]
            if data.get("publications"):
                result["publications"] = data["publications"]
                result["publications_count"] = len(data["publications"])
            # Core registry metadata the old wrapper dropped: the data license,
            # the canonical preferred_prefix casing, the resource version, the
            # provider URL formatters that resolve this prefix, the maintainer
            # contact, the source repository, and the identifier-construction
            # rules (banana / namespace_in_lui / rdf_uri_format). Each is
            # surfaced only when the record carries it.
            for passthrough in (
                "license",
                "preferred_prefix",
                "version",
                "contact",
                "repository",
                "providers",
                "rdf_uri_format",
                "banana",
                "namespace_in_lui",
                "depends_on",
                "appears_in",
                "download_json",
                "download_obo",
                "download_owl",
            ):
                if data.get(passthrough):
                    result[passthrough] = data[passthrough]
            # Deprecation is a flag: surface it whenever the record states it,
            # including an explicit False, so a deprecated prefix is never
            # returned as a plain success with no signal.
            if "deprecated" in data:
                result["deprecated"] = data["deprecated"]
            return {"status": "success", "data": result}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _get_prefix_mappings(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get cross-registry prefix mappings for a Bioregistry prefix.

        The per-prefix Bioregistry record carries a ``mappings`` object that maps
        the prefix to its equivalent in other registries (OBO Foundry, MIRIAM/
        identifiers.org, OLS, Name-to-Thing/N2T, BioPortal, FAIRsharing,
        BioContext, AberOWL, Wikidata, etc.). The standard get_registry tool
        drops this field; this operation surfaces it.
        """
        prefix = arguments.get("prefix", "")
        if not prefix:
            return {
                "status": "error",
                "error": "Parameter 'prefix' is required (e.g., 'chebi', 'go', 'uniprot', 'mondo')",
            }
        try:
            url = f"{BIOREGISTRY_API_URL}/registry/{prefix}"
            resp = requests.get(url, timeout=self.timeout)
            if resp.status_code == 404:
                return {
                    "status": "error",
                    "error": f"Registry prefix '{prefix}' not found. Try search_registries to find the correct prefix.",
                }
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"HTTP {resp.status_code} from Bioregistry",
                }
            data = resp.json()
            mappings = data.get("mappings", {})
            if not isinstance(mappings, dict):
                mappings = {}
            return {
                "status": "success",
                "data": {
                    "prefix": data.get("prefix", prefix),
                    "name": data.get("name", ""),
                    "mappings": mappings,
                },
                "metadata": {
                    "mapping_count": len(mappings),
                    "registries": sorted(mappings.keys()),
                },
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _registry_summary(self, prefix):
        """(name, description[:200]) of one registry entry; blanks if unavailable."""
        try:
            resp = requests.get(
                f"{BIOREGISTRY_API_URL}/registry/{prefix}", timeout=self.timeout
            )
            if resp.status_code == 200:
                data = resp.json()
                return data.get("name", "") or "", (data.get("description") or "")[:200]
        except Exception:
            pass
        return "", ""

    def _search_registries(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search across all registered resources."""
        query = arguments.get("query", "")
        if not query:
            return {
                "status": "error",
                "error": "Parameter 'query' is required (e.g., 'protein', 'gene ontology')",
            }
        limit = max(1, int(arguments.get("limit", 10)))
        offset = max(0, int(arguments.get("offset", 0)))
        try:
            url = f"{BIOREGISTRY_API_URL}/search"
            resp = requests.get(url, params={"q": query}, timeout=self.timeout)
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"HTTP {resp.status_code} from Bioregistry search",
                }
            results = resp.json()
            if not isinstance(results, list):
                results = []
            # The search endpoint only lists [prefix, matched alias] pairs (the alias
            # is usually empty), so names and descriptions come from each prefix's
            # registry record.
            hits = []
            for item in results[offset : offset + limit]:
                if isinstance(item, list) and item:
                    hits.append((item[0], item[1] if len(item) > 1 else ""))
                elif isinstance(item, dict):
                    hits.append((item.get("prefix", ""), ""))
                elif isinstance(item, str):
                    hits.append((item, ""))
            with ThreadPoolExecutor(max_workers=5) as pool:
                records = list(pool.map(lambda h: self._registry_summary(h[0]), hits))
            trimmed = []
            for (prefix, alias), (name, description) in zip(hits, records):
                row = {"prefix": prefix, "name": name, "description": description}
                if alias:
                    row["matched_alias"] = alias
                trimmed.append(row)
            return {
                "status": "success",
                "data": {
                    "query": query,
                    "results": trimmed,
                    "total": len(results),
                    "returned": len(trimmed),
                    "offset": offset,
                    "limit": limit,
                    "has_more": offset + len(trimmed) < len(results),
                    "truncated": offset + len(trimmed) < len(results),
                    "next_offset": offset + len(trimmed)
                    if offset + len(trimmed) < len(results)
                    else None,
                },
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}
