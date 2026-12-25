"""
Ensembl REST API Tool

This tool provides access to the Ensembl genome browser database for gene
lookup, sequence retrieval, variant information, homology data, and more.
"""

import re
import requests
from .base_tool import BaseTool
from .tool_registry import register_tool
from .http_utils import request_with_retry, upstream_reason_suffix

# Ensembl REST API Base URL
ENSEMBL_BASE_URL = "https://rest.ensembl.org"
GRCH37_BASE_URL = "https://grch37.rest.ensembl.org"
_ASSEMBLY_SERVERS = {
    "grch38": ENSEMBL_BASE_URL,
    "hg38": ENSEMBL_BASE_URL,
    "grch37": GRCH37_BASE_URL,
    "hg19": GRCH37_BASE_URL,
}

_HEADERS = {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "User-Agent": "ToolUniverse/1.0",
}
_ENS_ID = re.compile(r"^ENS[A-Z]*[0-9]+$", re.IGNORECASE)
_VERSIONED_ID = re.compile(r"^(ENS[A-Z]*[0-9]+)\.([0-9]+)$", re.IGNORECASE)
# Read by this wrapper, not by Ensembl.
_LOCAL_PARAMS = {"assembly", "offset", "limit", "gene_id", "variant_id"}
# Ensembl takes several species as a repeated parameter, not a comma list.
_SPECIES_LISTS = {
    "prune_species",
    "prune_taxon",
    "target_species",
    "target_taxon",
    "display_species_set",
}
_FEATURE_NAMES = {
    "constrained_element": "constrained",
    "simple_feature": "simple",
    "misc_feature": "misc",
}


@register_tool("EnsemblRESTTool")
class EnsemblRESTTool(BaseTool):
    """
    Generic Ensembl REST API tool.
    Handles all Ensembl endpoints based on endpoint template in JSON config.
    Supports path parameters (e.g., {species}, {id}) and query parameters.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint_template = tool_config.get("endpoint", "")
        self.param_schema = tool_config.get("parameter", {}).get("properties", {})
        self.required_params = tool_config.get("parameter", {}).get("required", [])
        # Allow per-tool timeout override via JSON config
        self.timeout = int(tool_config.get("timeout", 30))

    def _build_url(self, arguments: dict) -> str:
        """
        Combines endpoint_template (containing {xxx}) with path parameters
        from arguments.
        For example endpoint_template="/lookup/id/{id}",
        arguments={"id":"ENSG00000139618"}
        → Returns "https://rest.ensembl.org/lookup/id/ENSG00000139618"
        """
        url_path = self.endpoint_template
        # Find all {xxx} placeholders and replace with values from arguments
        for key in re.findall(r"\{([^{}]+)\}", self.endpoint_template):
            if key not in arguments:
                raise ValueError(f"Missing path parameter '{key}'")
            url_path = url_path.replace(f"{{{key}}}", str(arguments[key]))
        return ENSEMBL_BASE_URL + url_path

    def _query_params(self, arguments: dict) -> dict:
        """Query-string parameters: declared defaults, then the caller's values."""
        path_keys = set(re.findall(r"\{([^{}]+)\}", self.endpoint_template))
        values = {}
        for key, schema in self.param_schema.items():
            # Two defaults are not sent: Ensembl picks "type" from the ID (a
            # protein ID gives the protein), and "multiple_sequences" turns a
            # single record into a list (run() adds it when it is needed).
            if key not in path_keys and key not in ("type", "multiple_sequences"):
                if schema.get("default") is not None:
                    values[key] = schema["default"]
        values.update({k: v for k, v in arguments.items() if v is not None})

        params = {}
        for key, value in values.items():
            if key in path_keys or key in _LOCAL_PARAMS:
                continue
            if key in _SPECIES_LISTS and isinstance(value, str):
                value = [v.strip() for v in value.split(",") if v.strip()]
                if len(value) == 1:
                    value = value[0]
            elif value is True:
                value = 1
            elif value is False or value == 0:
                # Ensembl reads "False", and for most flags even "0", as "on".
                # Only these two are on by default and need the 0.
                if key not in ("aligned", "compact"):
                    continue
                value = 0
            params[key] = value
        return params

    def _get(self, base: str, path: str, params: dict):
        return request_with_retry(
            requests,
            "GET",
            base + path,
            params=params,
            headers=_HEADERS,
            timeout=self.timeout,
            max_attempts=3,
            backoff_seconds=0.5,
        )

    def _json(self, base: str, path: str, params: dict):
        response = self._get(base, path, params)
        response.raise_for_status()
        return response.json()

    def _lookup_gene(self, base: str, arguments: dict, notes: list):
        """A gene by symbol, by synonym, or by a stable ID of any species."""
        gene = str(arguments["gene_id"]).strip()
        species = arguments.get("species", "homo_sapiens")
        params = {"expand": 1} if arguments.get("expand") else {}
        try:
            return self._get_checked(base, f"/lookup/symbol/{species}/{gene}", params)
        except requests.exceptions.HTTPError as error:
            if error.response is None or error.response.status_code != 400:
                raise
            first_error = error
        # Not a symbol: perhaps a stable ID without the ENS prefix
        # (WBGene00006763, FBgn0003996, AT2G18790), perhaps a synonym (HER2).
        try:
            return self._get_checked(base, f"/lookup/id/{gene}", params)
        except requests.exceptions.HTTPError:
            pass
        try:
            hits = self._json(
                base,
                f"/xrefs/symbol/{species}/{gene}",
                {"object_type": "gene"},
            )
        except requests.exceptions.HTTPError:
            raise first_error
        # LRG_... repeats a gene that is also listed under its Ensembl ID.
        ids = sorted(
            {
                h["id"]
                for h in hits
                if h.get("type") == "gene" and not h["id"].startswith("LRG_")
            }
        )
        if not ids:
            raise first_error
        if len(ids) > 1:
            raise ValueError(
                f"'{gene}' is not an official symbol; as a synonym it belongs to "
                f"{len(ids)} genes: {', '.join(ids[:20])}. Look up one of these IDs."
            )
        found = self._get_checked(base, f"/lookup/id/{ids[0]}", params)
        name = found.json().get("display_name")
        notes.append(
            f"'{gene}' is not an official symbol; it is a synonym of {name} ({ids[0]})."
        )
        return found

    def _get_checked(self, base: str, path: str, params: dict):
        response = self._get(base, path, params)
        response.raise_for_status()
        return response

    def _xrefs_of_family(self, base: str, path: str, params: dict):
        """Second try for a database filter that matched nothing.

        Ensembl compares external_db with its own exact names ("UniProt" is
        "Uniprot/SWISSPROT", "Uniprot/SPTREMBL" and "Uniprot_gn") and, for a
        gene, leaves out what is attached to its transcripts and proteins.
        """
        wanted = params["external_db"]
        wider = {k: v for k, v in params.items() if k != "external_db"}
        if path.startswith("/xrefs/id/"):
            wider["all_levels"] = 1
        every = self._json(base, path, wider)
        key = re.sub(r"[^a-z0-9]", "", str(wanted).lower())
        key = {"ncbigene": "entrezgene", "entrez": "entrezgene"}.get(key, key)
        found, seen = [], set()
        for row in every:
            names = [
                re.sub(r"[^a-z0-9]", "", str(row.get(f) or "").lower())
                for f in ("dbname", "db_display_name")
            ]
            identity = (row.get("dbname"), row.get("primary_id"))
            if key and any(key in n for n in names) and identity not in seen:
                seen.add(identity)
                found.append(row)
        databases = sorted({r["dbname"] for r in every if r.get("dbname")})
        metadata = {"available_databases": databases}
        if found:
            matched = sorted({r["dbname"] for r in found})
            metadata["note"] = (
                f"'{wanted}' is not one of Ensembl's database names on this object; "
                f"these are the cross-references, including those of its transcripts "
                f"and proteins, from: {', '.join(matched)}."
            )
        else:
            metadata["note"] = (
                f"No cross-reference to '{wanted}'. "
                "available_databases lists the databases this query does have."
            )
        return found, metadata

    def _ontology_relatives(self, base: str, term: str, arguments: dict):
        """Ancestors or descendants, whichever way round Ensembl answers.

        Ensembl's /ontology/ancestors currently answers with descendants and
        /ontology/descendants with ancestors. The term's own record states its
        parents and children correctly, and tells the two apart.
        """
        wants_ancestors = "/ontology/ancestors" in self.endpoint_template
        record = self._json(base, f"/ontology/id/{term}", {})
        near = {
            side: {t["accession"] for t in record.get(side) or []}
            for side in ("parents", "children")
        }
        right, wrong = (
            ("parents", "children") if wants_ancestors else ("children", "parents")
        )
        if not near[right]:
            return []
        if not wants_ancestors and arguments.get("closest_term"):
            return record["children"]
        for endpoint in ("ancestors", "descendants"):
            rows = self._json(base, f"/ontology/{endpoint}/{term}", {})
            found = {t["accession"] for t in rows}
            if found & near[right] and not found & near[wrong]:
                return rows
        raise ValueError(
            f"Ensembl did not return the {right} of {term} it lists in the term record."
        )

    def run(self, arguments: dict):
        arguments = {k: v for k, v in dict(arguments).items() if v is not None}
        path_keys = re.findall(r"\{([^{}]+)\}", self.endpoint_template)
        for path_key in path_keys:
            default_val = self.param_schema.get(path_key, {}).get("default")
            if path_key not in arguments and default_val is not None:
                arguments[path_key] = default_val
        # Accept 'variant_id' as alias for 'id' (variation endpoints)
        if "id" not in arguments and arguments.get("variant_id"):
            arguments["id"] = arguments["variant_id"]

        for required_param in self.required_params:
            if required_param not in arguments:
                return {
                    "status": "error",
                    "error": f"Parameter '{required_param}' is required.",
                }

        assembly = str(arguments.get("assembly") or "GRCh38").strip()
        base = _ASSEMBLY_SERVERS.get(assembly.lower())
        if base is None:
            return {
                "status": "error",
                "error": (
                    f"Unknown assembly '{assembly}': use 'GRCh38' (hg38) or "
                    "'GRCh37' (hg19)."
                ),
            }

        # Ensembl's REST endpoints refuse a stable ID with its version.
        notes = []
        for key in ("id", "gene_id"):
            match = _VERSIONED_ID.match(str(arguments.get(key, "")).strip())
            if match:
                arguments[key] = match.group(1)
                notes.append(
                    f"Version {match.group(2)} of {match.group(1)} was asked for; "
                    "Ensembl answers with the version of its current release."
                )

        try:
            url = self._build_url(arguments)
        except ValueError as e:
            return {"status": "error", "error": str(e)}
        path = url[len(ENSEMBL_BASE_URL) :]
        url = base + path
        query_params = self._query_params(arguments)

        # The overlap API itself is not paginated: page locally over the
        # complete response, and say so.
        is_variant_region_tool = self.tool_config.get("name") == "ensembl_get_variants"
        variant_offset = max(int(arguments.get("offset", 0)), 0)
        variant_limit = arguments.get("limit", 500)
        if variant_limit is not None:
            variant_limit = min(max(int(variant_limit), 1), 5000)

        # Ensembl calls it "protein" and refuses "peptide".
        if (
            "/sequence/id" in self.endpoint_template
            and query_params.get("type") == "peptide"
        ):
            query_params["type"] = "protein"

        if "/overlap/region" in self.endpoint_template:
            feature = query_params.get("feature") or "variation"
            query_params["feature"] = _FEATURE_NAMES.get(feature, feature)

        # PECAN alignments exist for one species set only.
        if query_params.get("method") == "PECAN":
            query_params["species_set_group"] = "amniotes"

        metadata = {}
        content_type = "application/json"
        try:
            if "gene_id" in path_keys and not _ENS_ID.match(str(arguments["gene_id"])):
                response = self._lookup_gene(base, arguments, notes)
                data = response.json()
                if isinstance(response.url, str):
                    url = response.url
            elif re.match(r"/ontology/(ancestors|descendants)/", path):
                data = self._ontology_relatives(base, arguments["id"], arguments)
                # GO:0006915 has 4 is_a ancestors; Ensembl's copy leads to 1,
                # because its GO:0012501 has no parent.
                notes.append(
                    f"{len(data)} term(s), as far as Ensembl's copy of the "
                    "ontology leads. It lacks some relations, so this list can be "
                    "partial or empty: ols_get_term_ancestors and "
                    "ols_get_term_children read the ontology itself."
                )
            else:
                if "gene_id" in path_keys:
                    # A stable ID names its own species, so the defaulted
                    # species must not be sent: it would refuse other species.
                    path = f"/lookup/id/{arguments['gene_id']}"
                    url = base + path
                elif "/genetree/id/" in path and _ENS_ID.match(str(arguments["id"])):
                    if not arguments["id"].upper().startswith("ENSGT"):
                        # A gene: the tree it belongs to.
                        gene = self._json(base, f"/lookup/id/{arguments['id']}", {})
                        path = f"/genetree/member/id/{gene['species']}/{gene['id']}"
                        url = base + path
                response = self._get(base, path, query_params)
                if (
                    "/sequence/id" in path
                    and response.status_code == 400
                    and "multiple_sequences" in str(response.text)
                    and "multiple_sequences" not in arguments
                ):
                    query_params["multiple_sequences"] = 1
                    response = self._get(base, path, query_params)
                response.raise_for_status()
                data = response.json()
                content_type = response.headers.get("content-type", content_type)
                if data == [] and path.startswith("/xrefs/"):
                    if query_params.get("external_db"):
                        data, metadata = self._xrefs_of_family(base, path, query_params)
            if is_variant_region_tool and isinstance(data, list):
                total = len(data)
                end = total if variant_limit is None else variant_offset + variant_limit
                data = data[variant_offset:end]
                next_offset = variant_offset + len(data)
                has_more = next_offset < total
                metadata = {
                    "total_results": total,
                    "returned": len(data),
                    "offset": variant_offset,
                    "limit": variant_limit,
                    "has_more": has_more,
                    "truncated": has_more,
                    "next_offset": next_offset if has_more else None,
                    "pagination_scope": "ToolUniverse local pagination over the complete Ensembl response",
                }
            if notes:
                metadata = {**metadata, "note": " ".join(notes)}
            return {
                "status": "success",
                "data": data,
                "url": url,
                "content_type": content_type,
                **({"metadata": metadata} if metadata else {}),
            }

        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": (f"Ensembl API request timed out after {self.timeout}s"),
                "url": url,
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": (
                    f"Ensembl API returned HTTP {e.response.status_code}"
                    f"{upstream_reason_suffix(e.response)}"
                ),
                "url": url,
            }
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Ensembl API request failed: {str(e)}",
                "url": url,
            }
        except ValueError as e:
            return {"status": "error", "error": str(e), "url": url}
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error: {str(e)}",
                "url": url,
            }


# Legacy tool classes for backward compatibility
# These are kept for tools that might reference them directly
# New tools should use EnsemblRESTTool with endpoint templates


@register_tool("EnsemblLookupGene")
class EnsemblLookupGene(EnsemblRESTTool):
    """
    Legacy: Lookup gene information by ID or symbol.
    Use EnsemblRESTTool with endpoint='/lookup/id/{id}' instead.
    """

    def __init__(self, tool_config):
        # Convert to generic pattern
        tool_config["endpoint"] = "/lookup/id/{id}"
        super().__init__(tool_config)


@register_tool("EnsemblGetSequence")
class EnsemblGetSequence(EnsemblRESTTool):
    """
    Legacy: Get DNA or protein sequences.
    Use EnsemblRESTTool with endpoint='/sequence/id/{id}' instead.
    """

    def __init__(self, tool_config):
        # Convert to generic pattern
        tool_config["endpoint"] = "/sequence/id/{id}"
        super().__init__(tool_config)


@register_tool("EnsemblGetVariants")
class EnsemblGetVariants(EnsemblRESTTool):
    """
    Legacy: Get variant information.
    Use EnsemblRESTTool with endpoint='/overlap/region/{species}/{region}'
    instead.
    """

    def __init__(self, tool_config):
        # Convert to generic pattern
        tool_config["endpoint"] = "/overlap/region/{species}/{region}"
        super().__init__(tool_config)
