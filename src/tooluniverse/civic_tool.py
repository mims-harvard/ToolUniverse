"""
CIViC (Clinical Interpretation of Variants in Cancer) API tool for ToolUniverse.

CIViC is a community knowledgebase for expert-curated interpretations of variants
in cancer. It provides clinical evidence levels and interpretations.

API Documentation: https://civicdb.org/api
GraphQL Endpoint: https://civicdb.org/api/graphql
"""

import re
import requests
from typing import Dict, Any, Optional
from .base_tool import BaseTool
from .tool_registry import register_tool

# Base URL for CIViC
CIVIC_BASE_URL = "https://civicdb.org/api"
CIVIC_GRAPHQL_URL = f"{CIVIC_BASE_URL}/graphql"

# Fixed CIViC GraphQL enum vocabularies. An invalid value was passed straight to
# the API and came back as an opaque "GraphQL query errors" with no hint; we
# validate up front and name the allowed values instead.
CIVIC_EVIDENCE_TYPES = {
    "DIAGNOSTIC",
    "PROGNOSTIC",
    "PREDICTIVE",
    "PREDISPOSING",
    "FUNCTIONAL",
    "ONCOGENIC",
}
CIVIC_EVIDENCE_SIGNIFICANCES = {
    "SENSITIVITYRESPONSE",
    "RESISTANCE",
    "BETTER_OUTCOME",
    "POOR_OUTCOME",
    "POSITIVE",
    "NEGATIVE",
    "NA",
    "ADVERSE_RESPONSE",
    "PATHOGENIC",
    "LIKELY_PATHOGENIC",
    "BENIGN",
    "LIKELY_BENIGN",
    "UNCERTAIN_SIGNIFICANCE",
    "REDUCED_SENSITIVITY",
    "GAIN_OF_FUNCTION",
    "LOSS_OF_FUNCTION",
    "UNALTERED_FUNCTION",
    "NEOMORPHIC",
    "UNKNOWN",
    "DOMINANT_NEGATIVE",
    "PREDISPOSITION",
    "PROTECTIVENESS",
    "ONCOGENICITY",
    "LIKELY_ONCOGENIC",
}
CIVIC_EVIDENCE_DIRECTIONS = {"SUPPORTS", "DOES_NOT_SUPPORT", "NA"}

# Feature-26A-03 / Feature-26A-04: gene-symbol-prefixed variant spellings.
# Clinical writing joins the gene symbol and the variant designation into one
# token ("EGFRvIII", "BRAFV600E", "KRASG12C"), but CIViC stores the variant under
# the bare designation ("VIII", "V600E") and names its molecular profile
# "<GENE> <designation>". Every CIViC name filter (variants(name:),
# evidenceItems(molecularProfileName:)) is a case-insensitive *substring* match,
# so the joined spelling can never reach the curated record — it silently matches
# only same-spelled duplicate stubs, or nothing at all. We detect that spelling
# and query the gene-stripped form as well, then merge.
_GENE_SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9]*$")
# A trailing designation is recognized either by a lowercase initial ("vIII",
# "del", "fs") or by protein-change notation ("V600E", "G12C", "R175fs").
# Both require a character after the digits, so a plain gene symbol carrying
# digits ("ERBB2", "TP53") never splits.
_VARIANT_DESIGNATION_RES = (
    re.compile(r"^[a-z][A-Za-z0-9]*$"),
    re.compile(r"^[A-Z]\d+[A-Za-z*]\w*$"),
)
_GENE_PREFIX_MIN_LEN = 2


def _split_gene_prefixed_name(name: Any, gene: Optional[str] = None) -> Optional[tuple]:
    """Split a "<GENE><designation>" spelling into (gene_symbol, designation).

    When ``gene`` is supplied the caller has already named the gene, so a
    case-insensitive prefix match is authoritative. Otherwise the longest leading
    run that looks like a gene symbol and leaves a recognizable variant
    designation behind is used. Returns None when ``name`` is not a
    gene-symbol-prefixed spelling (including already-separated forms such as
    "EGFR VIII", which CIViC matches natively).
    """
    if not isinstance(name, str):
        return None
    name = name.strip()
    if not name:
        return None
    if isinstance(gene, str) and gene.strip():
        gene = gene.strip()
        if len(name) > len(gene) and name.upper().startswith(gene.upper()):
            designation = name[len(gene) :].lstrip(" \t:_.-")
            if designation:
                return gene.upper(), designation
        return None
    for cut in range(len(name) - 1, _GENE_PREFIX_MIN_LEN - 1, -1):
        prefix, designation = name[:cut], name[cut:]
        if _GENE_SYMBOL_RE.match(prefix) and any(
            pattern.match(designation) for pattern in _VARIANT_DESIGNATION_RES
        ):
            return prefix, designation
    return None


def _name_matches_any(name: Any, terms: list) -> bool:
    """True when any of ``terms`` occurs in ``name`` (case-insensitive)."""
    lowered = (name or "").lower() if isinstance(name, str) else ""
    return any(term.lower() in lowered for term in terms)


def _union_nodes_by_id(preferred: list, extra: list) -> list:
    """Concatenate two node lists, dropping repeats of an already-seen id."""
    merged = list(preferred)
    seen = {node.get("id") for node in preferred}
    for node in extra:
        if node.get("id") not in seen:
            seen.add(node.get("id"))
            merged.append(node)
    return merged


# Abbreviations CIViC does not register as disease aliases. Its disease filter is
# a substring of the full name, so these match nothing ("NSCLC") or unrelated
# names ("ALL" matches every "small", "MM" every "inflammatory").
CIVIC_DISEASE_ABBREVIATIONS = {
    "ALL": "Lymphoblastic Leukemia",
    "AML": "Acute Myeloid Leukemia",
    "CLL": "Chronic Lymphocytic Leukemia",
    "CML": "Chronic Myeloid Leukemia",
    "CRC": "Colorectal Cancer",
    "DLBCL": "Diffuse Large B-cell Lymphoma",
    "GBM": "Glioblastoma",
    "GIST": "Gastrointestinal Stromal Tumor",
    "HCC": "Hepatocellular Carcinoma",
    "HNSCC": "Head And Neck Squamous Cell Carcinoma",
    "MDS": "Myelodysplastic Syndrome",
    "MM": "Multiple Myeloma",
    "MPN": "Myeloproliferative Neoplasm",
    "NSCLC": "Lung Non-small Cell Carcinoma",
    "PDAC": "Pancreatic Ductal Adenocarcinoma",
    "RCC": "Renal Cell Carcinoma",
    "SCLC": "Lung Small Cell Carcinoma",
    "TNBC": "Triple-negative Breast Cancer",
}

# Single-record tools: the field that is null when the id does not exist.
_RECORD_FIELDS = {
    "civic_get_variant": ("variant", "variant_id"),
    "civic_get_evidence_item": ("evidenceItem", "evidence_id"),
    "civic_get_assertion": ("assertion", "assertion_id"),
    "civic_get_molecular_profile": ("molecularProfile", "molecular_profile_id"),
}


def _evidence_status_breakdown(profile: dict, connection: dict) -> Dict[str, Any]:
    """Split a molecular profile's evidence count by CIViC curation status.

    `MolecularProfile.evidenceItems` pools SUBMITTED (not yet peer-reviewed)
    evidence with ACCEPTED evidence and offers no status argument to filter it
    -- confirmed by introspection: the connection takes only
    (after, before, first, last, includeRejected). So the honest repair is to
    state the split rather than to filter.

    It matters because the pooled number reads as the peer-reviewed evidence for
    the variant and the sibling `civic_search_evidence_items` defaults to
    ACCEPTED, so the two tools answer "how much evidence is there" differently
    with nothing saying so. Confirmed live on profile 4432 ("EGFR L858R OR EGFR
    Exon 19 Deletion"): totalCount 13 = 10 accepted + 3 submitted, and EID12144
    is SUBMITTED at evidenceLevel A with SENSITIVITYRESPONSE -- a pre-review
    item that reads as top-tier evidence. Profile 4373 is 28 accepted + 16
    submitted, so its "44" overstates reviewed evidence by 57%.
    """
    counts = profile.get("evidenceCountsByStatus")
    if not isinstance(counts, dict):
        return {}
    accepted = counts.get("acceptedCount")
    submitted = counts.get("submittedCount")
    block: Dict[str, Any] = {
        "evidence_counts_by_status": {
            "accepted": accepted,
            "submitted": submitted,
            "rejected": counts.get("rejectedCount"),
        }
    }
    on_page = [
        node.get("status")
        for node in (connection.get("nodes") or [])
        if isinstance(node, dict)
    ]
    unreviewed_on_page = sum(1 for s in on_page if s and s != "ACCEPTED")
    block["unaccepted_evidence_on_this_page"] = unreviewed_on_page
    if submitted:
        block["evidence_status_note"] = (
            f"`evidence_total_results` pools CIViC curation statuses: of "
            f"{(accepted or 0) + submitted} items, {accepted} are ACCEPTED "
            f"(peer-reviewed) and {submitted} are SUBMITTED, i.e. curated but "
            "NOT yet reviewed -- a SUBMITTED item can carry evidenceLevel A. "
            "Each node states its own `status`; filter on it before counting "
            "evidence, or use civic_search_evidence_items, which restricts to "
            "ACCEPTED by default. CIViC's evidenceItems connection has no "
            "status argument, so this count cannot be narrowed server-side. "
            "REJECTED items are excluded by the service and are reported here "
            "only for completeness."
        )
    return block


def _gene_lookup_error(gene_name: str, failures: list) -> Dict[str, Any]:
    if failures:
        return {
            "status": "error",
            "error": (
                f"Could not look up gene '{gene_name}': CIViC did not answer "
                f"({failures[0]}). This is not a 'not found'; retry later."
            ),
        }
    return {
        "status": "error",
        "error": f"Gene '{gene_name}' not found in CIViC database",
    }


@register_tool("CIViCTool")
class CIViCTool(BaseTool):
    """
    Tool for querying CIViC (Clinical Interpretation of Variants in Cancer).

    CIViC provides:
    - Expert-curated cancer variant interpretations
    - Clinical evidence levels
    - Drug-variant associations
    - Disease-variant associations

    Uses GraphQL API. No authentication required. Free for academic/research use.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        fields = tool_config.get("fields", {})
        self.query_template: str = fields.get("query", "")
        self.operation_name: Optional[str] = fields.get("operation_name")
        self.timeout: int = tool_config.get("timeout", 30)
        # array_wrap: maps argument name -> GraphQL variable name, wrapping string in a list
        # e.g. {"gene_symbol": "entrezSymbols"} means arguments["gene_symbol"] -> variables["entrezSymbols"] = [value]
        self.array_wrap: Dict[str, str] = fields.get("array_wrap", {})
        # param_map: maps argument name -> GraphQL variable name (without list wrapping)
        # e.g. {"therapy": "therapyName"} means arguments["therapy"] -> variables["therapyName"] = value
        self.param_map: Dict[str, str] = fields.get("param_map", {})
        # variable_defaults: applies default values for GraphQL variables not supplied by user
        # e.g. {"status": "ACCEPTED"} sets status=ACCEPTED when not explicitly provided
        self.variable_defaults: Dict[str, Any] = fields.get("variable_defaults", {})

    def _build_graphql_query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Build GraphQL query from template and arguments."""
        query = self.query_template

        # GraphQL queries use variables, not string replacement
        # Extract variable names from query (e.g., $limit, $gene_id)
        import re

        var_matches = re.findall(r"\$(\w+)", query)

        # Map arguments to GraphQL variables
        # GraphQL variable names match argument names in our config
        variables = {}
        for var_name in var_matches:
            # Check if argument exists (variable name matches argument name)
            if var_name in arguments:
                variables[var_name] = arguments[var_name]

        # Handle array_wrap: convert string arguments to lists for array-typed GraphQL variables
        for arg_name, var_name in self.array_wrap.items():
            if arg_name in arguments and arguments[arg_name] is not None:
                val = arguments[arg_name]
                variables[var_name] = [val] if not isinstance(val, list) else val

        # Handle param_map: rename argument names to GraphQL variable names
        # Only sets the variable if not already set by direct name match
        for arg_name, var_name in self.param_map.items():
            if arg_name in arguments and arguments[arg_name] is not None:
                if var_name not in variables:
                    variables[var_name] = arguments[arg_name]

        # Apply variable_defaults: set defaults for variables not already set by arguments
        for var_name, default_val in self.variable_defaults.items():
            if var_name not in variables and var_name in var_matches:
                variables[var_name] = default_val

        payload = {"query": query}

        if self.operation_name:
            payload["operationName"] = self.operation_name

        if variables:
            payload["variables"] = variables

        return payload

    def _lookup_gene_id(
        self, gene_name: str, failures: Optional[list] = None
    ) -> Optional[int]:
        """Look up CIViC gene ID by gene symbol via GraphQL.

        None means "not found" only when `failures` is still empty: a request
        that failed appends its reason there. The two used to be the same None,
        so a timeout was reported as "Gene 'X' not found in CIViC database".
        """
        payload = {
            "query": "query GetGenes($entrezSymbols: [String!]) { genes(entrezSymbols: $entrezSymbols) { nodes { id name } } }",
            "variables": {"entrezSymbols": [gene_name.upper()]},
        }
        try:
            resp = requests.post(
                CIVIC_GRAPHQL_URL,
                json=payload,
                timeout=10,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}")
            data = resp.json().get("data", {})
            nodes = data.get("genes", {}).get("nodes", [])
            if nodes:
                return nodes[0]["id"]
            # CIViC matches genes by approved symbol only; HER2, for one, is
            # reachable through the feature typeahead, which knows aliases.
            by_alias = self._gene_with_alias(gene_name)
            if by_alias:
                return (by_alias.get("featureInstance") or {}).get("id")
        except Exception as e:
            if failures is not None:
                failures.append(str(e) or type(e).__name__)
        return None

    def _post_graphql(self, query: str, variables: Dict[str, Any]) -> Dict[str, Any]:
        """Send one GraphQL query and return its data; raises on any failure."""
        response = requests.post(
            CIVIC_GRAPHQL_URL,
            json={"query": query, "variables": variables},
            timeout=self.timeout,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("errors"):
            raise RuntimeError(str(payload["errors"])[:300])
        return payload.get("data") or {}

    def _gene_with_alias(self, alias: str) -> Optional[Dict[str, Any]]:
        """The one CIViC gene that lists ``alias`` as an alias, or None."""
        data = self._post_graphql(
            "query FindGeneByAlias($term: String!) { "
            "featureTypeahead(queryTerm: $term, featureType: GENE) "
            "{ id name featureAliases featureInstance { ... on Gene { id } } } }",
            {"term": alias},
        )
        matches = [
            row
            for row in data.get("featureTypeahead") or []
            if alias.strip().upper()
            in {str(a).strip().upper() for a in row.get("featureAliases") or []}
        ]
        return matches[0] if len(matches) == 1 else None

    def _rows_with_alias(self, kind: str, alias: str) -> list:
        """CIViC's diseases or therapies with an alias that contains ``alias``.

        The search filters read the name only, so "Keytruda" or "gastric cancer"
        finds nothing although CIViC records both as aliases.
        """
        root, argument, field = {
            "disease": (
                "browseDiseases",
                "diseaseAlias",
                "diseaseAliases evidenceItemCount",
            ),
            "therapy": ("browseTherapies", "therapyAlias", "therapyAliases"),
        }[kind]
        try:
            data = self._post_graphql(
                f"query FindByAlias($alias: String!) {{ {root}(first: 50, "
                f"{argument}: $alias) {{ nodes {{ name {field} }} }} }}",
                {"alias": alias},
            )
            nodes = (data.get(root) or {}).get("nodes") or []
        except Exception:
            return []
        return [node for node in nodes if node.get("name")]

    def _names_with_alias(self, kind: str, alias: str) -> list:
        """CIViC names of the diseases or therapies with exactly this alias."""
        field = {"disease": "diseaseAliases", "therapy": "therapyAliases"}[kind]
        wanted = alias.strip().lower()
        return [
            node["name"]
            for node in self._rows_with_alias(kind, alias)
            if wanted in {str(a).strip().lower() for a in node.get(field) or []}
        ]

    def _search_by_registered_name(
        self, tool_name: str, root_field: str, arguments: Dict[str, Any]
    ) -> tuple:
        """Search; when nothing matches, retry with the names behind the aliases.

        Returns (payload, arguments used, notes).
        """
        arguments = dict(arguments)
        notes = []
        disease = arguments.get("disease") or arguments.get("disease_name")
        full_name = CIVIC_DISEASE_ABBREVIATIONS.get(str(disease or "").strip().upper())
        if full_name:
            arguments.pop("disease_name", None)
            arguments["disease"] = full_name
            notes.append(
                f"disease '{disease}' → '{full_name}' (CIViC matches full names)"
            )
        payload = self._execute_paginated_search(arguments, root_field)
        connection = (payload.get("data") or {}).get(root_field) or {}
        if payload.get("errors"):
            return payload, arguments, notes
        # A page past the end of a real match has no rows but a count.
        if connection.get("nodes") or connection.get("totalCount"):
            first_page = not arguments.get("after")
            if (
                first_page
                and isinstance(disease, str)
                and disease.strip()
                and not full_name
            ):
                wanted = disease.strip().lower()
                elsewhere = [
                    f"'{node['name']}'"
                    for node in sorted(
                        self._rows_with_alias("disease", disease),
                        key=lambda node: -(node.get("evidenceItemCount") or 0),
                    )
                    if wanted not in node["name"].lower()
                ]
                if elsewhere:
                    payload["alias_note"] = (
                        f"Only disease names containing '{disease}' were searched. "
                        "CIViC also has it in an alias of "
                        f"{', '.join(elsewhere[:5])}; search that name for the rest."
                    )
            return payload, arguments, notes
        retry = dict(arguments)
        found = []
        for kind, value in (
            ("therapy", arguments.get("therapy") or arguments.get("therapy_name")),
            ("disease", None if full_name else disease),
        ):
            if not isinstance(value, str) or not value.strip():
                continue
            names = self._names_with_alias(kind, value)
            if not names or any(value.strip().lower() in n.lower() for n in names):
                continue
            retry.pop(f"{kind}_name", None)
            retry[kind] = names[0]
            others = (
                f"; also an alias of {', '.join(names[1:6])}, not searched"
                if names[1:]
                else ""
            )
            found.append(
                f"{kind} '{value}' → '{names[0]}' (registered in CIViC as an "
                f"alias of it{others})"
            )
        if not found:
            return payload, arguments, notes
        payload = self._execute_paginated_search(retry, root_field)
        return payload, retry, notes + found

    def _get_variants_for_gene_id(
        self,
        gene_id: int,
        limit: int = 500,
        after: Optional[str] = None,
        name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Fetch variants for a given CIViC gene_id via GraphQL.

        Feature-45A-01: CIViC API caps variants(first:) at 100 server-side.
        Use cursor-based pagination to fetch all variants up to `limit`.
        """
        # Feature-41A-02: include feature { id name } so callers can distinguish
        # e.g. KRAS G12C (ID 78) from NRAS G12C (ID 897).
        PAGINATED_QUERY = (
            "query GetVariantsByGene($gene_id: Int!, $page_size: Int, "
            "$after: String, $name: String) { "
            "gene(id: $gene_id) { id name "
            "variants(first: $page_size, after: $after, name: $name) { "
            "totalCount "
            "nodes { id name ... on GeneVariant { feature { id name } } } "
            "pageInfo { hasNextPage endCursor } } } }"
        )
        PAGE_SIZE = 100  # CIViC server max per page
        all_nodes: list = []
        cursor = after
        gene_meta: Dict[str, Any] = {}
        total_count: Optional[int] = None
        # Page budget. The loop's only exits were "hasNextPage is false" and "no
        # endCursor", both of which are the server's to give: a page carrying
        # zero nodes with hasNextPage true never grows all_nodes, and a server
        # repeating the same endCursor never advances, so either one spins this
        # request forever inside a tool the harness itself calls. The budget is
        # derived from the caller's own limit rather than fixed, so it cannot
        # truncate a request that is making progress -- ceil(limit/PAGE_SIZE)
        # full pages suffice by construction, and the spare page absorbs a
        # short page from server-side filtering. Reaching it means the pages
        # stopped advancing.
        max_pages = -(-limit // PAGE_SIZE) + 1
        page_info: Dict[str, Any] = {"hasNextPage": False, "endCursor": None}
        try:
            for _ in range(max_pages):
                if len(all_nodes) >= limit:
                    break
                fetch = min(PAGE_SIZE, limit - len(all_nodes))
                variables: Dict[str, Any] = {
                    "gene_id": gene_id,
                    "page_size": fetch,
                }
                if cursor:
                    variables["after"] = cursor
                if name:
                    variables["name"] = name
                resp = requests.post(
                    CIVIC_GRAPHQL_URL,
                    json={
                        "query": PAGINATED_QUERY,
                        "operationName": "GetVariantsByGene",
                        "variables": variables,
                    },
                    timeout=30,
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                )
                resp.raise_for_status()
                body = resp.json()
                if body.get("errors"):
                    return {
                        "status": "error",
                        "error": "GraphQL query errors",
                        "errors": body["errors"],
                    }
                gene_data = (body.get("data") or {}).get("gene")
                if not gene_data:
                    return {
                        "status": "error",
                        "error": (
                            f"CIViC has no gene with id {gene_id}. CIViC gene ids are "
                            "its own, not Entrez ids; pass gene_name to look one up."
                        ),
                    }
                if not gene_meta:
                    gene_meta = {
                        "id": gene_data.get("id"),
                        "name": gene_data.get("name"),
                    }
                variants_block = gene_data.get("variants", {})
                if total_count is None:
                    total_count = variants_block.get("totalCount")
                nodes = variants_block.get("nodes", [])
                all_nodes.extend(nodes)
                page_info = variants_block.get("pageInfo", {})
                if not page_info.get("hasNextPage") or not nodes:
                    break
                next_cursor = page_info.get("endCursor")
                if not next_cursor or next_cursor == cursor:
                    break
                cursor = next_cursor
            # Feature-46B-01: deduplicate by variant ID (prevents pagination overlap artifacts)
            seen_ids: set = set()
            deduped: list = []
            name_count: Dict[str, int] = {}
            for node in all_nodes:
                node_id = node.get("id")
                if node_id not in seen_ids:
                    seen_ids.add(node_id)
                    # Strip leading/trailing whitespace from variant names (API artifact)
                    if "name" in node and isinstance(node["name"], str):
                        node["name"] = node["name"].strip()
                    deduped.append(node)
                    name = node.get("name", "")
                    name_count[name] = name_count.get(name, 0) + 1
            all_nodes = deduped
            # Flag variant names that appear multiple times (distinct CIViC records)
            duplicate_names = [n for n, c in name_count.items() if c > 1]
            # Reassemble in the original single-request structure.
            # totalCount is how many variants the gene has in CIViC; len(nodes)
            # is only how many `limit` allowed through. Dropping it left callers
            # reporting the page size as if it were the gene's variant count.
            returned = all_nodes[:limit]
            # More rows exist when CIViC says so, when `limit` cut the fetched
            # nodes, or (on a first page) when fewer than totalCount came back.
            has_more = (
                bool(page_info.get("hasNextPage"))
                or len(all_nodes) > limit
                or (
                    after is None
                    and total_count is not None
                    and len(returned) < total_count
                )
            )
            variants_out: Dict[str, Any] = {
                "nodes": returned,
                "pageInfo": {
                    "hasNextPage": has_more,
                    "endCursor": page_info.get("endCursor"),
                },
            }
            if total_count is not None:
                variants_out["totalCount"] = total_count
            data = {
                "gene": {
                    **gene_meta,
                    "variants": variants_out,
                }
            }
            returned = len(returned)
            metadata: Dict[str, Any] = {
                "source": "CIViC",
                "format": "GraphQL",
                "returned": returned,
                "total_results": total_count,
                "limit": limit,
                "has_more": has_more,
                "next_cursor": page_info.get("endCursor") if has_more else None,
                "result_set_complete": after is None
                and total_count is not None
                and returned == total_count,
            }
            if duplicate_names:
                metadata["note"] = (
                    f"Multiple distinct CIViC variant records share the same name(s): "
                    f"{', '.join(duplicate_names[:5])}. These are separate entries with different "
                    f"IDs (e.g., from different molecular profiles or evidence contexts) — "
                    f"use the variant ID to distinguish them."
                )
            return {
                "status": "success",
                "data": data,
                "metadata": metadata,
            }
        except Exception as e:
            return {"status": "error", "error": f"CIViC API request failed: {str(e)}"}

    def _execute_paginated_search(
        self, arguments: Dict[str, Any], root_field: str
    ) -> Dict[str, Any]:
        """Fetch a CIViC GraphQL connection without treating its page cap as a total."""
        requested_limit = arguments.get("limit", 20)
        if (
            not isinstance(requested_limit, int)
            or isinstance(requested_limit, bool)
            or requested_limit < 1
        ):
            raise ValueError("limit must be a positive integer")
        requested_limit = min(requested_limit, 1000)

        all_nodes = []
        cursor = arguments.get("after")
        total_count = None
        page_info: Dict[str, Any] = {"hasNextPage": False, "endCursor": None}
        while len(all_nodes) < requested_limit:
            page_args = dict(arguments)
            page_args["limit"] = min(100, requested_limit - len(all_nodes))
            if cursor:
                page_args["after"] = cursor
            else:
                page_args.pop("after", None)

            response = requests.post(
                CIVIC_GRAPHQL_URL,
                json=self._build_graphql_query(page_args),
                timeout=self.timeout,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": "ToolUniverse/CIViC",
                },
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("errors"):
                return payload

            connection = payload.get("data", {}).get(root_field, {})
            if total_count is None:
                total_count = connection.get("totalCount")
            nodes = connection.get("nodes", [])
            all_nodes.extend(nodes)
            page_info = connection.get("pageInfo", {})
            if not page_info.get("hasNextPage") or not nodes:
                break
            cursor = page_info.get("endCursor")
            if not cursor:
                break

        connection_out: Dict[str, Any] = {
            "nodes": all_nodes[:requested_limit],
            "pageInfo": page_info,
        }
        if total_count is not None:
            connection_out["totalCount"] = total_count
        return {"data": {root_field: connection_out}}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the CIViC GraphQL API call."""
        tool_name = self.tool_config.get("name", "")

        # civic_get_variants_by_gene: resolve gene_name → gene_id if needed
        if tool_name == "civic_get_variants_by_gene":
            if not arguments.get("gene_id"):
                gene_name = (
                    arguments.get("gene_name")
                    or arguments.get("gene")
                    or arguments.get("gene_symbol")  # Feature-47A-01
                    or arguments.get("query")
                )
                if not gene_name:
                    return {
                        "status": "error",
                        "error": "gene_id or gene_name is required for civic_get_variants_by_gene",
                    }
                failures: list = []
                gene_id = self._lookup_gene_id(gene_name, failures)
                if gene_id is None:
                    return _gene_lookup_error(gene_name, failures)
                arguments = dict(arguments)
                arguments["gene_id"] = gene_id
            return self._get_variants_for_gene_id(
                arguments["gene_id"],
                arguments.get("limit", 500),
                arguments.get("after"),
            )

        # Feature-40B-01: civic_search_evidence_items — warn on unsupported gene/variant params.
        # Feature-41A-03: also catch molecular_profile_id (integer) — no GraphQL binding.
        # Feature-61A-001: extend to catch ANY unrecognized parameter that would be silently
        # ignored, causing unfiltered evidence dumps (e.g. description="ESR1", gene_id=38).
        if tool_name == "civic_search_evidence_items":
            # Validate enum-valued filters up front: an invalid value (e.g.
            # evidence_type="BANANA") was passed straight to the CIViC GraphQL API
            # and returned an opaque "GraphQL query errors" with no hint of what
            # was wrong or what is valid.
            for _enum_arg, _valid in (
                ("evidence_type", CIVIC_EVIDENCE_TYPES),
                ("significance", CIVIC_EVIDENCE_SIGNIFICANCES),
                ("evidence_direction", CIVIC_EVIDENCE_DIRECTIONS),
            ):
                _val = arguments.get(_enum_arg)
                if _val is None:
                    continue
                if str(_val).upper() not in _valid:
                    return {
                        "status": "error",
                        "error": (
                            f"Invalid {_enum_arg} '{_val}'. Allowed values: "
                            + ", ".join(sorted(_valid))
                            + "."
                        ),
                    }
                # The check above is case-insensitive but the value was sent as
                # written, so a spelling this validator had just ACCEPTED was
                # then refused by CIViC's GraphQL enum -- confirmed live:
                # evidence_type="predictive" came back as the opaque
                # '{"status":"error","error":"GraphQL query errors"}' this
                # validator exists to prevent ('Expected "predictive" to be one
                # of: DIAGNOSTIC, PROGNOSTIC, PREDICTIVE, ...'). `status` was
                # already uppercased further down; these three were not.
                if isinstance(_val, str) and _val != _val.upper():
                    arguments = dict(arguments)
                    arguments[_enum_arg] = _val.upper()
            _known_params = {
                "molecular_profile",
                "disease",
                "disease_name",
                "therapy",
                "status",
                "limit",
                "evidence_type",
                "significance",
                "evidence_direction",
                "after",
                "operation",
            }
            # Also include names reachable via param_map and array_wrap
            _known_params.update(self.param_map.keys())
            _known_params.update(self.array_wrap.keys())
            # Legacy unsupported params with specific hints
            legacy_unsupported = [
                p
                for p in ("gene", "variant", "gene_name", "molecular_profile_id")
                if arguments.get(p)
            ]
            # Any other unrecognized params
            other_unknown = [
                p
                for p in arguments
                if p not in _known_params
                and p not in ("gene", "variant", "gene_name", "molecular_profile_id")
            ]
            if legacy_unsupported:
                gene = arguments.get("gene") or arguments.get("gene_name")
                variant = arguments.get("variant")
                mol_id = arguments.get("molecular_profile_id")
                profile_hint = ""
                if gene and variant:
                    profile_hint = f' Try: molecular_profile="{gene} {variant}"'
                elif gene:
                    profile_hint = f' Try: molecular_profile="{gene}"'
                elif mol_id:
                    profile_hint = (
                        f" For integer ID filtering, use civic_get_evidence_item with the "
                        f"evidence ID, or civic_get_variant with the variant ID."
                    )
                return {
                    "status": "error",
                    "error": f"Unsupported parameter(s) for civic_search_evidence_items: {', '.join(legacy_unsupported)}. "
                    "Supported filters: molecular_profile (string, e.g. 'BRAF V600E'), "
                    "therapy, disease, status, evidence_type (PREDICTIVE, DIAGNOSTIC, "
                    "PROGNOSTIC, PREDISPOSING, ONCOGENIC, FUNCTIONAL)." + profile_hint,
                }
            if other_unknown:
                return {
                    "status": "error",
                    "error": (
                        f"Unrecognized parameter(s) for civic_search_evidence_items:"
                        f" {', '.join(sorted(other_unknown))}. These are silently ignored by"
                        f" the CIViC GraphQL API, returning unfiltered results."
                        f" Supported filters: molecular_profile, disease, therapy, status,"
                        f" evidence_type, significance, limit."
                    ),
                }

        # civic_search_molecular_profiles only filters by query/name (free-text)
        # + limit; the GraphQL query binds nothing else. A param like variant_id
        # (a very natural thing to pass -- "profiles for CIViC variant 78") was
        # silently ignored, returning the full unfiltered profile list (BRAF
        # V600E, ERBB2 Amplification, ...) as a plausible-but-wrong "success".
        # Reject unrecognized params with an actionable hint, mirroring
        # civic_search_evidence_items.
        if tool_name == "civic_search_molecular_profiles":
            _known = {"query", "name", "limit", "operation", "after"}
            _known.update(self.param_map.keys())
            _known.update(self.array_wrap.keys())
            unknown = sorted(k for k in arguments if k not in _known)
            if unknown:
                return {
                    "status": "error",
                    "error": (
                        f"Unrecognized parameter(s) for civic_search_molecular_profiles:"
                        f" {', '.join(unknown)}. These are silently ignored by the CIViC"
                        f" GraphQL API, returning the full unfiltered profile list."
                        f" Supported filters: query (or name, free-text e.g. 'KRAS G12C'),"
                        f" limit. To get profiles for a specific variant id, use"
                        f" civic_get_variant with that id."
                    ),
                }

        # civic_search_variants: if gene/gene_name provided, look up gene_id then get variants.
        # Feature-41A-01: also handle combined gene+query — get gene variants, filter client-side.
        if tool_name == "civic_search_variants":
            gene_name = (
                arguments.get("gene")
                or arguments.get("gene_name")
                or arguments.get("gene_symbol")  # Feature-47A-01
            )
            # Feature-53B-004: variant_name parameter was silently ignored — only "query" was
            # checked. Users naturally pass variant_name='S249C' expecting it to filter
            # variants client-side, just like query='S249C' does.
            # Feature-54A-005: when BOTH query and variant_name are provided and differ,
            # silently dropping one is confusing. Apply AND logic and add a note.
            raw_query = arguments.get("query")
            raw_variant_name = arguments.get("variant_name") or arguments.get("variant")
            # Feature-66A-002: strip leading/trailing whitespace from query/variant inputs
            if raw_query and isinstance(raw_query, str):
                raw_query = raw_query.strip()
            if raw_variant_name and isinstance(raw_variant_name, str):
                raw_variant_name = raw_variant_name.strip()
            _both_provided = (
                raw_query and raw_variant_name and raw_query != raw_variant_name
            )
            if _both_provided:
                # AND logic: we'll filter on both below
                query_term = raw_query
                _secondary_term = raw_variant_name
            else:
                query_term = raw_query or raw_variant_name
                _secondary_term = None
            # Feature-66A-001: variant_name was silently ignored on the no-gene GraphQL path
            # because _build_graphql_query only reads arguments["query"]. Forward query_term
            # into arguments["query"] so the no-gene path correctly filters by variant name.
            if query_term and not arguments.get("query"):
                arguments = dict(arguments)
                arguments["query"] = query_term
            if gene_name:
                failures: list = []
                gene_id = self._lookup_gene_id(gene_name, failures)
                if gene_id is None:
                    return _gene_lookup_error(gene_name, failures)
                # Feature-43B-01: when gene+query combined, always fetch up to 200 variants
                # before client-side filtering; the user's limit applies to the OUTPUT,
                # not the pre-filter fetch — otherwise alphabetically early variants may
                # block clinically important ones (e.g. FLT3 ITD at position >10).
                user_limit = arguments.get("limit")
                if query_term:
                    # The name filter runs at CIViC: VHL has 912 variants, so
                    # filtering a first page of 500 here lost nearly half.
                    split = _split_gene_prefixed_name(query_term, gene_name)
                    result = self._get_variants_for_gene_id(
                        gene_id, 1000, name=split[1] if split else query_term
                    )
                else:
                    result = self._get_variants_for_gene_id(gene_id, user_limit or 500)
                # If query also provided, filter returned variants by name client-side
                if query_term and isinstance(result.get("data"), dict):
                    gene_data = result["data"].get("gene", {})
                    nodes = gene_data.get("variants", {}).get("nodes", [])
                    q_lower = query_term.lower()
                    # Feature-26A-03: when the caller writes the gene symbol as a
                    # prefix of the variant name (EGFRvIII), the joined spelling
                    # cannot substring-match the record CIViC stores under the bare
                    # designation (VIII) — it reaches only same-spelled duplicate
                    # stubs. Match on both spellings and merge.
                    _primary_split = _split_gene_prefixed_name(query_term, gene_name)
                    _primary_terms = [query_term]
                    if _primary_split:
                        _primary_terms.append(_primary_split[1])
                    filtered = [
                        v
                        for v in nodes
                        if _name_matches_any(v.get("name"), _primary_terms)
                    ]
                    # Feature-54A-005: AND logic when both query and variant_name provided
                    _secondary_split = None
                    if _secondary_term:
                        _secondary_split = _split_gene_prefixed_name(
                            _secondary_term, gene_name
                        )
                        _secondary_terms = [_secondary_term]
                        if _secondary_split:
                            _secondary_terms.append(_secondary_split[1])
                        filtered = [
                            v
                            for v in filtered
                            if _name_matches_any(v.get("name"), _secondary_terms)
                        ]
                        result["filter_note"] = (
                            f"Both query='{raw_query}' and variant_name='{raw_variant_name}' "
                            f"were provided; applied AND logic (variants matching both terms)."
                        )
                    # Truncate to user-requested limit AFTER filtering
                    n_matching = len(filtered)
                    if user_limit:
                        filtered = filtered[:user_limit]
                    has_more = n_matching > len(filtered)
                    gene_data.get("variants", {}).update(
                        {
                            "nodes": filtered,
                            "totalCount": n_matching,
                            "pageInfo": {"hasNextPage": has_more, "endCursor": None},
                        }
                    )
                    result.get("metadata", {}).update(
                        {
                            "returned": len(filtered),
                            "total_results": n_matching,
                            "limit": user_limit,
                            "has_more": has_more,
                            "next_cursor": None,
                            "result_set_complete": not has_more,
                        }
                    )
                    if has_more:
                        result["metadata"]["truncation_note"] = (
                            f"{n_matching} variants match; raise limit to see all."
                        )
                    # Feature-26A-03: disclose the gene-prefix expansion — a caller
                    # must never be unable to tell that two spellings were unioned.
                    _prefix_notes = []
                    for _raw_form, _split in (
                        (query_term, _primary_split),
                        (_secondary_term, _secondary_split),
                    ):
                        if _split:
                            _prefix_notes.append(
                                f"'{_raw_form}' carries the gene symbol as a prefix, but CIViC "
                                f"stores {_split[0]} variants under the bare designation, so both "
                                f"'{_raw_form}' and '{_split[1]}' were matched within {_split[0]} "
                                f"and the results merged (de-duplicated by variant id)."
                            )
                    if _prefix_notes:
                        result["normalization_note"] = (
                            "Gene-prefixed input expanded: "
                            + " ".join(_prefix_notes)
                            + " These records differ in curation depth — check each one's"
                            " molecularProfileScore with civic_get_variant before relying on it."
                        )
                    # Feature-48B-02: recompute duplicate names among filtered results only.
                    # The metadata.note from _get_variants_for_gene_id cites duplicates from ALL
                    # gene variants; after filtering, only filtered duplicates are relevant.
                    if "metadata" in result:
                        filtered_name_count: Dict[str, int] = {}
                        for v in filtered:
                            n = v.get("name", "")
                            filtered_name_count[n] = filtered_name_count.get(n, 0) + 1
                        filtered_dups = [
                            n for n, c in filtered_name_count.items() if c > 1
                        ]
                        if filtered_dups:
                            result["metadata"]["note"] = (
                                f"Multiple distinct CIViC variant records share the same name(s): "
                                f"{', '.join(filtered_dups[:5])}. These are separate entries — "
                                f"use the variant ID to distinguish them."
                            )
                        else:
                            result["metadata"].pop("note", None)
                    # Feature-43A-04: when gene+query filter returns empty, add a helpful note.
                    # Feature-44A-01: also provide gene-specific alternative query terms for
                    # common oncology terms that CIViC names differently (e.g., "truncating"
                    # → use "LOSS" or "Loss-of-function" for BRCA1/BRCA2 in CIViC).
                    if not filtered:
                        fusion_hint = ""
                        alt_hint = ""
                        if "fusion" in q_lower:
                            # Feature-56A-006: BICC1 was hardcoded as an example but it's only a
                            # real partner for FGFR2, not other genes. Use a validated lookup table.
                            _FUSION_EXAMPLES = {
                                "ALK": "EML4",
                                "ROS1": "CD74",
                                "RET": "KIF5B",
                                "NTRK1": "TPM3",
                                "FGFR2": "BICC1",
                                "FGFR3": "TACC3",
                                "PDGFRA": "FIP1L1",
                                "BCR": "ABL1",
                                "ABL1": "BCR",
                            }
                            _partner = _FUSION_EXAMPLES.get(gene_name, "PARTNER")
                            _example = (
                                f"'{_partner}::{gene_name} Fusion'"
                                if _partner != "PARTNER"
                                else f"'{gene_name}::GENE2 Fusion'"
                            )
                            fusion_hint = (
                                f" CIViC stores fusion events as molecular profiles "
                                f"rather than gene variants. Try civic_search_evidence_items "
                                f"with molecular_profile='{gene_name}::PARTNER Fusion' "
                                f"(e.g., {_example})."
                            )
                        # Provide alternative query suggestions for common terms CIViC names differently
                        _alt_suggestions: Dict[str, str] = {
                            "truncat": "Try query='LOSS' or query='Loss-of-function' — CIViC uses these terms for truncating/LOF variants.",
                            "loss of function": "Try query='LOSS' or query='Loss-of-function'.",
                            "lof": "Try query='LOSS' or query='Loss-of-function'.",
                            "amplif": "Try query='AMPLIFICATION'.",
                            "delet": "Try query='DELETION' or query='LOSS'.",
                            "overexpress": "Try query='OVEREXPRESSION'.",
                            "missense": "Try query='V600E' or another specific amino acid change — CIViC indexes by specific variant names.",
                        }
                        for term, suggestion in _alt_suggestions.items():
                            if term in q_lower:
                                alt_hint = f" {suggestion}"
                                break
                        # Show available variant names to guide the user
                        sample = self._get_variants_for_gene_id(gene_id, 10)
                        available_names = [
                            v.get("name", "")
                            for v in ((sample.get("data") or {}).get("gene") or {})
                            .get("variants", {})
                            .get("nodes", [])
                        ]
                        available_str = (
                            f" Available {gene_name} variant names include: {', '.join(available_names[:8])}."
                            if available_names
                            else ""
                        )
                        result["note"] = (
                            f"No variants found matching '{query_term}' in {gene_name}."
                            + fusion_hint
                            + alt_hint
                            + available_str
                        )
                return result

        # Track input normalizations to disclose them in the result (Feature-55A-008).
        _mp_normalized_from = None
        _alias_notes: list = []
        _alias_hint = None
        submitted_disease = arguments.get("disease") or arguments.get("disease_name")
        _mp_joined = None
        _mp_joined_nodes: list = []

        # Feature-63B-002: CIViC status uses a strict GraphQL enum (ACCEPTED, SUBMITTED, etc.)
        # that requires uppercase. Normalize status to uppercase to prevent enum validation
        # errors when users pass lowercase/mixed-case values like "accepted".
        if tool_name == "civic_search_evidence_items":
            status_val = arguments.get("status")
            if (
                status_val
                and isinstance(status_val, str)
                and status_val != status_val.upper()
            ):
                arguments = dict(arguments)
                arguments["status"] = status_val.upper()

        # Feature-55B-005: CIViC uses double-colon notation for fusion molecular profiles
        # (e.g., "BCR::ABL1 Fusion", "EML4::ALK Fusion"). Users often write hyphenated
        # fusions (e.g., "BCR-ABL1 Fusion") which silently returns 0 results.
        # Feature-56A-001: the original regex matched mutation notation too (e.g., EGFR-T790M,
        # BRAF-V600E, KRAS-G12C) because T790M/V600E/G12C start with an uppercase letter.
        # Fix: skip normalization when the second part matches HGVS protein-change format
        # (single uppercase letter + digits + uppercase letter/asterisk, e.g. T790M, G12C).
        if tool_name in ("civic_search_evidence_items", "civic_search_variants"):
            import re as _re

            mol_profile = arguments.get("molecular_profile")
            if mol_profile and isinstance(mol_profile, str):

                def _maybe_fuse(m: "_re.Match") -> str:
                    """Replace GENE1-GENE2 with GENE1::GENE2, but not GENE-MutationNotation."""
                    second = m.group(2)
                    # Protein-change notation: single letter + digits + letter/asterisk (e.g. T790M)
                    if _re.match(r"^[A-Z]\d+[A-Z*]?$", second):
                        return m.group(0)  # leave unchanged
                    return m.group(1) + "::" + second

                normalized_mp = _re.sub(
                    r"\b([A-Z][A-Z0-9]*)-([A-Z][A-Z0-9]+)\b",
                    _maybe_fuse,
                    mol_profile,
                )
                if normalized_mp != mol_profile:
                    _mp_normalized_from = mol_profile
                    arguments = dict(arguments)
                    arguments["molecular_profile"] = normalized_mp

        try:
            if tool_name == "civic_search_variants":
                data = self._execute_paginated_search(arguments, "variants")
            elif tool_name == "civic_search_evidence_items":
                # "BRAFV600E" is not a substring of "BRAF V600E", the way CIViC
                # writes it. Page and count the separated spelling; the joined
                # one is asked too, once, and merged further down.
                _mp_split = _split_gene_prefixed_name(
                    arguments.get("molecular_profile")
                )
                if _mp_split:
                    _mp_joined = arguments["molecular_profile"]
                    if not arguments.get("after"):
                        _payload = self._execute_paginated_search(
                            arguments, "evidenceItems"
                        )
                        _mp_joined_nodes = (
                            (_payload.get("data") or {}).get("evidenceItems") or {}
                        ).get("nodes") or []
                    arguments = dict(arguments)
                    arguments["molecular_profile"] = " ".join(_mp_split)
                data, arguments, _alias_notes = self._search_by_registered_name(
                    tool_name, "evidenceItems", arguments
                )
            elif tool_name == "civic_search_assertions":
                data, arguments, _alias_notes = self._search_by_registered_name(
                    tool_name, "assertions", arguments
                )
            else:
                payload = self._build_graphql_query(arguments)
                response = requests.post(
                    CIVIC_GRAPHQL_URL,
                    json=payload,
                    timeout=self.timeout,
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "User-Agent": "ToolUniverse/CIViC",
                    },
                )
                response.raise_for_status()
                data = response.json()

                if tool_name == "civic_search_genes" and not data.get("errors"):
                    symbol = next(
                        (
                            arguments[k]
                            for k in ("name", "query", "gene_name")
                            if isinstance(arguments.get(k), str)
                        ),
                        None,
                    )
                    found = ((data.get("data") or {}).get("genes") or {}).get("nodes")
                    if symbol and not found:
                        by_alias = self._gene_with_alias(symbol)
                        if by_alias:
                            data["data"]["genes"] = self._post_graphql(
                                self.query_template,
                                {"entrezSymbols": [by_alias["name"]]},
                            )["genes"]
                            _alias_notes = [
                                f"gene '{symbol}' → '{by_alias['name']}' "
                                "(registered in CIViC as an alias of it)"
                            ]

                browse = {
                    "civic_search_diseases": ("disease", "browseDiseases"),
                    "civic_search_therapies": ("therapy", "browseTherapies"),
                }.get(tool_name)
                text = arguments.get("name") or arguments.get("query")
                if browse and isinstance(text, str) and not data.get("errors"):
                    kind, root = browse
                    found = ((data.get("data") or {}).get(root) or {}).get("nodes")
                    names = []
                    abbreviated = CIVIC_DISEASE_ABBREVIATIONS.get(text.strip().upper())
                    if kind == "disease" and abbreviated:
                        # "ALL" and "MM" also match unrelated names.
                        names = [abbreviated]
                    elif not found:
                        names = self._names_with_alias(kind, text)
                    if names:
                        retry = {**arguments, "name": names[0]}
                        data = {
                            "data": self._post_graphql(
                                self.query_template,
                                self._build_graphql_query(retry)["variables"],
                            )
                        }
                        _alias_notes = [
                            f"{kind} '{text}' → '{names[0]}' "
                            + (
                                "(CIViC matches full names)"
                                if names == [abbreviated]
                                else "(registered in CIViC as an alias of "
                                f"{', '.join(names[:6])})"
                            )
                        ]

            # Check for GraphQL errors
            if "errors" in data:
                return {
                    "status": "error",
                    "error": "GraphQL query errors",
                    "errors": data["errors"],
                    "query": arguments,
                }

            if data.get("alias_note"):
                _alias_hint = data["alias_note"]
            if tool_name in _RECORD_FIELDS:
                record_field, id_argument = _RECORD_FIELDS[tool_name]
                if (data.get("data") or {}).get(record_field) is None:
                    return {
                        "status": "error",
                        "error": (
                            f"CIViC has no record with {id_argument} "
                            f"{arguments.get(id_argument)}."
                        ),
                        "query": arguments,
                    }

            result = {
                "status": "success",
                "data": data.get("data", {}),
                "metadata": {
                    "source": "CIViC (Clinical Interpretation of Variants in Cancer)",
                    "format": "GraphQL",
                    "endpoint": CIVIC_GRAPHQL_URL,
                },
            }

            if tool_name in (
                "civic_search_genes",
                "civic_search_variants",
                "civic_search_evidence_items",
                "civic_search_assertions",
                "civic_search_molecular_profiles",
                "civic_search_diseases",
                "civic_search_therapies",
            ):
                root_field = {
                    "civic_search_genes": "genes",
                    "civic_search_variants": "variants",
                    "civic_search_evidence_items": "evidenceItems",
                    "civic_search_assertions": "assertions",
                    "civic_search_molecular_profiles": "molecularProfiles",
                    "civic_search_diseases": "browseDiseases",
                    "civic_search_therapies": "browseTherapies",
                }[tool_name]
                connection = result["data"].get(root_field, {})
                page_info = connection.get("pageInfo", {})
                # browseDiseases and browseTherapies carry BOTH counts, and
                # only one of them answers the question asked: measured
                # 2026-11-13, `totalCount` is 466 diseases and 674 therapies
                # for every query including one matching nothing, while
                # `filteredCount` reads 9 for "Melanoma", 126 for "carcinoma",
                # 0 for "zzzzznotadisease". An earlier round dropped
                # totalCount from these two queries because it is not a
                # denominator; the denominator was the field beside it.
                total = connection.get("filteredCount")
                if total is None:
                    total = connection.get("totalCount")
                result["metadata"].update(
                    {
                        "returned": len(connection.get("nodes", [])),
                        "total_results": total,
                        "total_results_is_exact": total is not None,
                        "has_more": bool(page_info.get("hasNextPage")),
                        "next_cursor": page_info.get("endCursor")
                        if page_info.get("hasNextPage")
                        else None,
                    }
                )
                if connection.get("filteredCount") is not None:
                    result["metadata"]["total_records_unfiltered"] = connection.get(
                        "totalCount"
                    )
                    result["metadata"]["total_results_scope"] = (
                        "filteredCount: records matching this query. "
                        "total_records_unfiltered is the whole table and is the "
                        "same for every query."
                    )

            # A name filter that matches several diseases unions them, and the
            # union is invisible in the count: `disease="Melanoma"` returns 235
            # evidence items drawn from SEVEN diseases -- Melanoma (151), Skin
            # Melanoma (55), Uveal (17), Acral Lentiginous (5), Mucosal (4),
            # Spitzoid (2), Malignant Anus Melanoma (1). 235 is neither the
            # parent disease's own 304 nor any one ontology term's count, and
            # nothing in the response said which diseases had been pooled. The
            # rows carry their disease, so this is a tally of what came back,
            # not a second request.
            if tool_name == "civic_search_evidence_items" and (
                arguments.get("disease") or arguments.get("disease_name")
            ):
                tally = {}
                for node in result["data"].get("evidenceItems", {}).get("nodes") or []:
                    disease = node.get("disease") or {}
                    key = disease.get("id")
                    if key is None:
                        continue
                    row = tally.setdefault(
                        key,
                        {
                            "id": key,
                            "name": disease.get("name"),
                            "doid": disease.get("doid"),
                            "evidence_items_on_this_page": 0,
                        },
                    )
                    row["evidence_items_on_this_page"] += 1
                matched = sorted(
                    tally.values(),
                    key=lambda r: -r["evidence_items_on_this_page"],
                )
                result["metadata"]["disease_filter"] = {
                    "submitted": submitted_disease,
                    "matching": "case-insensitive substring of the disease name",
                    "diseases_on_this_page": matched,
                    "note": (
                        "This filter is a name substring, not an ontology term "
                        "or a subtype expansion. It unions every CIViC disease "
                        "whose name contains the string, so the result is not "
                        "any one disease's evidence and is not the ontology "
                        "subtree of one either -- a disease whose name does not "
                        "contain the string is absent however closely related "
                        "it is. `diseases_on_this_page` is what came back here; "
                        "call civic_search_diseases with the same string for "
                        "every disease it matches and each one's "
                        "evidenceItemCount."
                    ),
                }

            if tool_name == "civic_get_molecular_profile":
                profile = result["data"].get("molecularProfile") or {}
                connection = profile.get("evidenceItems") or {}
                page_info = connection.get("pageInfo") or {}
                has_more = bool(page_info.get("hasNextPage"))
                result["metadata"].update(
                    {
                        "evidence_returned": len(connection.get("nodes", [])),
                        "evidence_total_results": connection.get("totalCount"),
                        "evidence_total_results_is_exact": connection.get("totalCount")
                        is not None,
                        "evidence_has_more": has_more,
                        "next_evidence_cursor": page_info.get("endCursor")
                        if has_more
                        else None,
                        **_evidence_status_breakdown(profile, connection),
                    }
                )

            if tool_name == "civic_get_variant":
                variant = result["data"].get("variant") or {}
                connection = variant.get("molecularProfiles") or {}
                page_info = connection.get("pageInfo") or {}
                has_more = bool(page_info.get("hasNextPage"))
                result["metadata"].update(
                    {
                        "molecular_profiles_returned": len(connection.get("nodes", [])),
                        "molecular_profiles_total_results": connection.get(
                            "totalCount"
                        ),
                        "molecular_profiles_total_results_is_exact": connection.get(
                            "totalCount"
                        )
                        is not None,
                        "molecular_profiles_has_more": has_more,
                        "next_molecular_profile_cursor": page_info.get("endCursor")
                        if has_more
                        else None,
                    }
                )

            if _alias_hint:
                result["alias_note"] = _alias_hint

            # Feature-55A-008 / Feature-55B-005: disclose any input normalizations applied.
            _norm_parts = list(_alias_notes)
            if _mp_normalized_from:
                _norm_parts.append(
                    f"molecular_profile '{_mp_normalized_from}' → '{arguments.get('molecular_profile')}'"
                    " (CIViC uses double-colon '::' for fusion gene pairs)"
                )
            if _norm_parts:
                result["normalization_note"] = (
                    "Input auto-normalized: " + "; ".join(_norm_parts) + "."
                )

            # Feature-50A-001: warn when civic_search_evidence_items combined
            # molecular_profile+disease filter returns 0 results.
            # Feature-52A-004: auto-probe with molecular_profile only to surface the actual
            # CIViC disease names that have evidence, so users can correct the disease name.
            if tool_name == "civic_search_evidence_items":
                mol_profile = arguments.get("molecular_profile")
                disease = arguments.get("disease") or arguments.get("disease_name")

                # Feature-26A-04: a gene-symbol-prefixed profile name ("EGFRvIII",
                # "BRAFV600E") cannot substring-match CIViC's "<GENE> <designation>"
                # profile ("EGFR VIII", "BRAF V600E"), so it silently returns a small
                # plausible subset (or nothing) while most of the evidence is dropped.
                # Query the separated form as well and merge, but only when the input
                # actually carries a gene prefix — no extra round-trip otherwise.
                if _mp_joined:
                    _connection = result["data"]["evidenceItems"]
                    _nodes = _connection.get("nodes") or []
                    # The separated form is the exact CIViC profile, so it leads the
                    # merged list; nothing found under the original spelling is dropped.
                    _merged = _union_nodes_by_id(_nodes, _mp_joined_nodes)
                    _total = (_connection.get("totalCount") or len(_nodes)) + (
                        len(_merged) - len(_nodes)
                    )
                    _connection.update({"nodes": _merged, "totalCount": _total})
                    result["metadata"].update(
                        {"returned": len(_merged), "total_results": _total}
                    )
                    _note = (
                        f"Gene-prefixed input expanded: CIViC names this profile "
                        f"'<gene> <designation>', so '{mol_profile}' was searched "
                        f"({len(_nodes)} item(s) on this page) and merged with the "
                        f"{len(_mp_joined_nodes)} item(s) found under '{_mp_joined}', "
                        f"which are added to the first page."
                    )
                    result["normalization_note"] = " ".join(
                        filter(None, [result.get("normalization_note"), _note])
                    )

                # Feature-63B-002: CIViC GraphQL uses substring/contains matching for
                # molecularProfileName — compound profiles like "BRAF V600E OR KIAA1549::BRAF
                # Fusion" are returned when filtering for "BRAF V600E" because the substring
                # matches. Disclose non-exact matches so users can confirm relevance.
                if mol_profile:
                    _ev_nodes_exact_check = (
                        result.get("data", {}).get("evidenceItems", {}).get("nodes", [])
                    )
                    if _ev_nodes_exact_check:
                        _mp_lower = mol_profile.lower()
                        _non_exact_profiles = [
                            node.get("molecularProfile", {}).get("name", "")
                            for node in _ev_nodes_exact_check
                            if node.get("molecularProfile", {}).get("name", "").lower()
                            != _mp_lower
                            and node.get("molecularProfile", {}).get("name", "")
                        ]
                        if _non_exact_profiles:
                            _unique_non_exact = sorted(set(_non_exact_profiles))[:3]
                            result["molecular_profile_match_note"] = (
                                f"CIViC uses substring/contains matching for molecular_profile "
                                f"— results include any profile whose name contains "
                                f"'{mol_profile}' as a substring, not only exact matches. "
                                f"Non-exact profiles in these results: "
                                + ", ".join(f"'{p}'" for p in _unique_non_exact)
                                + ". Review the molecularProfile.name field in each result to "
                                "confirm clinical relevance."
                            )

                # Feature-57A-005: fire when ANY disease filter is set (not just mol_profile+disease)
                if disease:
                    evidence_nodes = (
                        result.get("data", {}).get("evidenceItems", {}).get("nodes", [])
                    )
                    if len(evidence_nodes) == 0:
                        # Auto-probe: re-run without disease filter to find actual disease names
                        actual_diseases: list = []
                        probe_total = 0
                        try:
                            probe_args = {
                                k: v
                                for k, v in arguments.items()
                                if k not in ("disease", "disease_name")
                            }
                            probe_args["limit"] = 50
                            probe_payload = self._build_graphql_query(probe_args)
                            probe_resp = requests.post(
                                CIVIC_GRAPHQL_URL,
                                json=probe_payload,
                                timeout=self.timeout,
                                headers={
                                    "Content-Type": "application/json",
                                    "Accept": "application/json",
                                },
                            )
                            probe = (probe_resp.json().get("data") or {}).get(
                                "evidenceItems"
                            ) or {}
                            probe_nodes = probe.get("nodes") or []
                            probe_total = probe.get("totalCount") or len(probe_nodes)
                            actual_diseases = sorted(
                                {
                                    node.get("disease", {}).get("name", "")
                                    for node in probe_nodes
                                    if node.get("disease", {}).get("name")
                                }
                            )
                        except Exception:
                            pass

                        # Build context string for hint message
                        therapy = arguments.get("therapy")
                        if mol_profile:
                            _ctx = f"molecular_profile='{mol_profile}'"
                        elif therapy:
                            _ctx = f"therapy='{therapy}'"
                        else:
                            _ctx = "the specified filter"

                        if actual_diseases:
                            disease_hint = (
                                f" CIViC has {probe_total} evidence items for "
                                f"{_ctx} across these diseases: "
                                + ", ".join(f"'{d}'" for d in actual_diseases[:10])
                                + ". Use one of these disease names."
                            )
                        else:
                            disease_hint = (
                                f" Try retrying with {_ctx} "
                                "(remove the disease filter) to see all evidence."
                            )
                        # Feature-59A-001: disclose ACCEPTED filter that may be hiding evidence
                        _status_used = arguments.get(
                            "status", self.variable_defaults.get("status", "ACCEPTED")
                        )
                        _status_note = ""
                        if str(_status_used).upper() == "ACCEPTED":
                            _status_note = (
                                " CIViC defaults to ACCEPTED evidence only — "
                                "add status='SUBMITTED' to include pre-review evidence."
                            )
                        result["warning"] = (
                            f"No evidence items found for {_ctx} "
                            f"AND disease='{disease}'. CIViC applies AND logic across all "
                            "filters, and the disease text must be part of CIViC's own name "
                            "(e.g., 'Lung Non-small Cell Carcinoma', not "
                            "'Non-small Cell Lung Carcinoma')."
                            + disease_hint
                            + _status_note
                        )

                # Feature-56A-002: when molecular_profile alone returns 0 results (no disease,
                # no therapy filter), warn — especially if input was auto-normalized (fusion fix
                # may have converted a mutation like EGFR-T790M to EGFR::T790M incorrectly).
                therapy = arguments.get("therapy")
                if mol_profile and not disease and not therapy:
                    evidence_nodes = (
                        result.get("data", {}).get("evidenceItems", {}).get("nodes", [])
                    )
                    if len(evidence_nodes) == 0:
                        mp_warn = f"No evidence items found for molecular_profile='{mol_profile}'."
                        # Feature-59A-001: ACCEPTED filter may be hiding evidence. Disclose the active
                        # status filter so users know to try status='SUBMITTED' if evidence exists
                        # only in pre-review form (common for rare cancers and newer variants).
                        _status_used = arguments.get(
                            "status", self.variable_defaults.get("status", "ACCEPTED")
                        )
                        if str(_status_used).upper() == "ACCEPTED":
                            mp_warn += (
                                " CIViC defaults to ACCEPTED (peer-reviewed) evidence only. "
                                "If this variant has recent or emerging evidence it may be "
                                "SUBMITTED (pre-review) — add status='SUBMITTED' to include it."
                            )
                        if _mp_normalized_from:
                            mp_warn += (
                                f" Note: your input '{_mp_normalized_from}' was auto-normalized"
                                f" to '{mol_profile}' as a gene fusion. If this is a point"
                                " mutation (e.g., EGFR T790M), use space-separated notation"
                                " instead (CIViC does not use hyphens for mutations)."
                            )
                        elif _re.search(
                            r"\b[A-Z][A-Z0-9]*-[A-Z]\d+[A-Z*]?\b", mol_profile
                        ):
                            # Input looks like GENE-Mutation (e.g., EGFR-T790M) — not normalized
                            # because we correctly identified it as a mutation, not a fusion.
                            # Suggest space-separated notation which CIViC actually uses.
                            space_form = mol_profile.replace("-", " ", 1)
                            mp_warn += (
                                f" If '{mol_profile}' is a point mutation, try"
                                f" molecular_profile='{space_form}' (CIViC uses"
                                " 'GENE Mutation' with a space, not a hyphen)."
                            )
                        result["warning"] = mp_warn

                # Feature-53B-002: warn when molecular_profile+therapy returns 0 results.
                # Feature-54A-001: auto-probe available therapies for the molecular profile
                # so users can identify the correct exact therapy name from CIViC.
                if mol_profile and therapy and not disease:
                    evidence_nodes = (
                        result.get("data", {}).get("evidenceItems", {}).get("nodes", [])
                    )
                    if len(evidence_nodes) == 0:
                        # Auto-probe: re-run without therapy filter to find actual therapy names
                        available_therapies: list = []
                        try:
                            probe_args = {
                                k: v
                                for k, v in arguments.items()
                                if k not in ("therapy",)
                            }
                            probe_args["limit"] = 50
                            probe_payload = self._build_graphql_query(probe_args)
                            probe_resp = requests.post(
                                CIVIC_GRAPHQL_URL,
                                json=probe_payload,
                                timeout=self.timeout,
                                headers={
                                    "Content-Type": "application/json",
                                    "Accept": "application/json",
                                },
                            )
                            probe_nodes = (
                                probe_resp.json()
                                .get("data", {})
                                .get("evidenceItems", {})
                                .get("nodes", [])
                            )
                            available_therapies = sorted(
                                {
                                    t.get("name", "")
                                    for node in probe_nodes
                                    for t in node.get("therapies", [])
                                    if t.get("name")
                                }
                            )
                        except Exception:
                            pass

                        if available_therapies:
                            therapy_hint = (
                                f" CIViC has evidence for '{mol_profile}' with these "
                                f"therapies: "
                                + ", ".join(f"'{t}'" for t in available_therapies[:10])
                                + ". Use one of these therapy names."
                            )
                        else:
                            therapy_hint = (
                                f" Try removing the therapy filter and searching only by "
                                f"molecular_profile='{mol_profile}' to see all available evidence."
                            )
                        result["therapy_warning"] = (
                            f"No evidence items found for molecular_profile='{mol_profile}' "
                            f"AND therapy='{therapy}'. The therapy filter matches any part of "
                            "CIViC's therapy name, ignoring case; no name or registered "
                            "alias gave a match for this profile." + therapy_hint
                        )

            # Feature-67B-002: detect "GENE VARIANT" combined input in variant_name returning
            # empty — CIViC stores variants without gene prefix (e.g., "L858R" not "EGFR L858R").
            if tool_name == "civic_search_variants":
                _variant_nodes = (
                    result.get("data", {}).get("variants", {}).get("nodes", [])
                )
                # Feature-26A-03: same expansion on the no-gene path — variants(name:)
                # is a substring filter, so a gene-prefixed spelling reaches only
                # same-spelled stubs. Re-query the bare designation and keep the hits
                # that belong to the prefixed gene.
                _vn_split = _split_gene_prefixed_name(arguments.get("query"))
                if _vn_split:
                    _vn_gene, _vn_designation = _vn_split
                    _vn_alt_nodes: list = []
                    try:
                        _vn_alt_args = dict(arguments)
                        _vn_alt_args["query"] = _vn_designation
                        _vn_alt_args["limit"] = 100
                        _vn_alt_resp = requests.post(
                            CIVIC_GRAPHQL_URL,
                            json=self._build_graphql_query(_vn_alt_args),
                            timeout=self.timeout,
                            headers={
                                "Content-Type": "application/json",
                                "Accept": "application/json",
                            },
                        )
                        _vn_alt_nodes = [
                            node
                            for node in _vn_alt_resp.json()
                            .get("data", {})
                            .get("variants", {})
                            .get("nodes", [])
                            if (node.get("feature") or {}).get("name", "").upper()
                            == _vn_gene
                        ]
                    except Exception:
                        _vn_alt_nodes = []
                    _vn_merged = _union_nodes_by_id(_vn_alt_nodes, _variant_nodes)
                    if len(_vn_merged) > len(_variant_nodes):
                        result.setdefault("data", {}).setdefault("variants", {})[
                            "nodes"
                        ] = _vn_merged
                        _added = len(_vn_merged) - len(_variant_nodes)
                        _total = (result["metadata"].get("total_results") or 0) + _added
                        result["data"]["variants"]["totalCount"] = _total
                        result["metadata"].update(
                            {"returned": len(_vn_merged), "total_results": _total}
                        )
                        _variant_nodes = _vn_merged
                        result["normalization_note"] = (
                            f"Gene-prefixed input expanded: '{arguments.get('query')}' carries "
                            f"the gene symbol as a prefix, but CIViC stores {_vn_gene} variants "
                            f"under the bare designation, so '{_vn_designation}' was queried as "
                            f"well and the {_vn_gene} matches merged in (de-duplicated by variant "
                            f"id). These records differ in "
                            f"curation depth — check each one's molecularProfileScore with "
                            f"civic_get_variant before relying on it."
                        )
                if len(_variant_nodes) == 0:
                    import re as _re_vn

                    _raw_vn = (
                        arguments.get("variant_name")
                        or arguments.get("variant")
                        or arguments.get("query")
                        or ""
                    )
                    if _raw_vn and _re_vn.match(r"^[A-Z][A-Z0-9]+\s+\S", str(_raw_vn)):
                        _vn_parts = str(_raw_vn).split(None, 1)
                        result["hint"] = (
                            f"No variants found for '{_raw_vn}'. CIViC stores variants "
                            f"without the gene prefix — try gene_name='{_vn_parts[0]}' "
                            f"with variant_name='{_vn_parts[1]}'."
                        )

            # Feature-60A-001: when evidence items ARE returned under ACCEPTED-only filter,
            # disclose the filter so users know SUBMITTED items may also exist.
            if tool_name == "civic_search_evidence_items":
                evidence_nodes = (
                    result.get("data", {}).get("evidenceItems", {}).get("nodes", [])
                )
                if len(evidence_nodes) > 0:
                    _status_used = arguments.get(
                        "status", self.variable_defaults.get("status", "ACCEPTED")
                    )
                    if str(_status_used).upper() == "ACCEPTED":
                        result["status_note"] = (
                            f"Showing {len(evidence_nodes)} ACCEPTED (peer-reviewed) evidence"
                            " items. Additional SUBMITTED (pre-review) items may exist —"
                            " add status='SUBMITTED' to include them."
                        )

            return result

        except requests.RequestException as e:
            return {
                "status": "error",
                "error": f"CIViC API request failed: {str(e)}",
                "query": arguments,
            }
        except ValueError as e:
            return {"status": "error", "error": str(e), "query": arguments}
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error: {str(e)}",
                "query": arguments,
            }
