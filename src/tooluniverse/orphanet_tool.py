"""
Orphanet API tool for ToolUniverse.

Orphanet is the reference portal for rare diseases and orphan drugs.
This tool uses the Orphadata API and RDcode API for programmatic access.

API Documentation:

- Orphadata: https://api.orphadata.com/
- RDcode: https://api.orphacode.org/
"""

import re
import requests
import urllib.parse
from typing import Dict, Any, Optional, List
from .base_tool import BaseTool
from .tool_registry import register_tool

# Base URLs for Orphanet APIs
ORPHADATA_API_URL = "https://api.orphadata.com"
RDCODE_API_URL = "https://api.orphacode.org"

# RDcode API requires apiKey header (any value accepted)
RDCODE_API_KEY = "ToolUniverse"


# How many subtypes of a parent disease are asked for their genes in one call.
_MAX_SUBTYPES = 20

# A term written as a gene symbol: FBN1, HLA-B, C9orf72. Lower-case words such
# as "fibrillin" or "p53" are searched for in gene names as well.
_GENE_SYMBOL = re.compile(r"^(?:[A-Z][A-Z0-9-]*|C(?:\d+|X|Y)orf\d+)$")


def _text(value):
    """What a field holds, with an upstream ``null`` read as "not reported".

    Orphadata sends a field it has no value for in two ways: it leaves the key
    out, and it sends the key with an explicit ``null``. ``get(key, "")`` only
    covers the first, so the second reached the caller as ``None`` where the
    schema promises a string -- measured on ``ValMoy`` (mean_value), which is
    null on 1 of the 59 prevalence records of ORPHA:558. Both forms mean the
    same thing here, so both read as "".
    """
    return "" if value is None else value


def get_rdcode_headers():
    """Get headers for RDcode API requests."""
    return {
        "Accept": "application/json",
        "User-Agent": "ToolUniverse/Orphanet",
        "apiKey": RDCODE_API_KEY,
    }


def normalize_lang(lang: str) -> str:
    """Convert language code to uppercase as required by RDcode API."""
    return lang.upper() if lang else "EN"


def _encode_orphadata_gene_name(name: str) -> str:
    """URL-encode a gene name for the Orphadata /genes/names/{name} path.

    Fix-R30D-2: some official gene names contain a literal "/" (e.g. "lamin
    A/C" for LMNA) -- confirmed live that Orphadata's router 404s on the
    correctly percent-encoded form (%2F) but succeeds if the slash is
    replaced with a hyphen first. Only affects this Orphadata gene-name
    endpoint, not the separate RDcode disease-name search endpoints.
    """
    return urllib.parse.quote(name.replace("/", "-"), safe="")


def _incomplete(failed_parts: List[str]) -> Dict[str, Any]:
    """Metadata saying which parts of an answer could not be fetched."""
    return {
        "incomplete": True,
        "failed_parts": failed_parts,
        "note": (
            "The request for these parts failed, so they are unknown, not "
            f"absent: {', '.join(failed_parts)}. Retry later."
        ),
    }


def _same_char_class(a: str, b: str) -> bool:
    """True when two characters continue the same token (digit-digit or
    letter-letter)."""
    return (a.isdigit() and b.isdigit()) or (a.isalpha() and b.isalpha())


def _name_contains_disease(candidate_name: str, disease_name: str) -> bool:
    """True when `candidate_name` names a subtype of `disease_name`.

    A plain substring test is wrong here: Orphanet's preferred terms are
    numbered, so "Mucopolysaccharidosis type 1" (ORPHA:579, MPS I) is a
    substring of "Mucopolysaccharidosis type 10" (ORPHA:662216, MPS X) and the
    gene lookup for MPS I answered with ARSK -- the MPS X gene -- instead of
    IDUA. The same collision hits "Familial hyperaldosteronism type I" vs
    "type II/III/IV", "Mucolipidosis type II" vs "type III", "Achondroplasia"
    vs "Pseudoachondroplasia" and "Neuroblastoma" vs "Ganglioneuroblastoma".

    So require the occurrence to sit on token boundaries: the characters
    flanking it may not continue the same class (digit or letter) as the
    adjacent character of the disease name. Real subtype names are unaffected,
    because they extend the parent name across a class change -- a space, a
    comma or a letter after a digit ("Mucopolysaccharidosis type 4A",
    "Mucopolysaccharidosis type 2, severe form", "Autosomal dominant
    Charcot-Marie-Tooth disease type 2N").
    """
    disease_lower = (disease_name or "").lower()
    candidate_lower = (candidate_name or "").lower()
    if not disease_lower:
        return False
    start = 0
    while True:
        index = candidate_lower.find(disease_lower, start)
        if index < 0:
            return False
        end = index + len(disease_lower)
        before_ok = index == 0 or not _same_char_class(
            candidate_lower[index - 1], disease_lower[0]
        )
        after_ok = end >= len(candidate_lower) or not _same_char_class(
            candidate_lower[end], disease_lower[-1]
        )
        if before_ok and after_ok:
            return True
        start = index + 1


@register_tool("OrphanetTool")
class OrphanetTool(BaseTool):
    """
    Tool for querying Orphanet rare disease database.

    Orphanet provides:

    - Rare disease nomenclature and classification
    - Disease-gene associations
    - Epidemiology data (prevalence, inheritance)
    - Expert centers and patient organizations

    RDcode API requires apiKey header (any value accepted).
    Orphadata API is free public access.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout: int = tool_config.get("timeout", 30)
        self.parameter = tool_config.get("parameter", {})

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute Orphanet API call based on operation type."""
        # Normalize orpha_code aliases
        if not arguments.get("orpha_code"):
            alias = (
                arguments.get("orphacode")
                or arguments.get("orpha_id")
                or arguments.get("disease_id")
            )
            if alias:
                arguments = dict(arguments, orpha_code=alias)
        operation = arguments.get("operation", "")
        # Auto-fill operation from tool config const if not provided by user
        if not operation:
            operation = self.get_schema_const_operation()

        if operation == "search_diseases":
            return self._search_diseases(arguments)
        elif operation == "get_disease":
            return self._get_disease(arguments)
        elif operation == "get_genes":
            return self._get_genes(arguments)
        elif operation == "get_classification":
            return self._get_classification(arguments)
        elif operation == "search_by_name":
            return self._search_by_name(arguments)
        elif operation == "get_phenotypes":
            return self._get_phenotypes(arguments)
        elif operation == "get_epidemiology":
            return self._get_epidemiology(arguments)
        elif operation == "get_natural_history":
            return self._get_natural_history(arguments)
        elif operation == "get_gene_diseases":
            return self._get_gene_diseases(arguments)
        elif operation == "get_icd_mapping":
            return self._get_icd_mapping(arguments)
        else:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}. Supported: search_diseases, get_disease, get_genes, get_classification, search_by_name, get_phenotypes, get_epidemiology, get_natural_history, get_gene_diseases, get_icd_mapping",
            }

    def _search_diseases(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Search Orphanet for rare diseases by query term.

        Args:
            arguments: Dict containing:

                - query: Search query (disease name, keyword)
                - limit: Maximum results to return (default: 20)
                - lang: Language code (en, fr, de, etc.). Default: en
        """
        query = arguments.get("query", "")
        if not query:
            return {"status": "error", "error": "Missing required parameter: query"}

        lang = normalize_lang(arguments.get("lang") or arguments.get("language", "en"))
        try:
            limit = int(arguments.get("limit", 20))
        except (TypeError, ValueError):
            limit = 20
        limit = max(1, min(limit, 200))
        try:
            offset = max(0, int(arguments.get("offset", 0)))
        except (TypeError, ValueError):
            offset = 0

        try:
            # Use RDcode API for approximate name search
            # URL pattern: /{lang}/ClinicalEntity/ApproximateName/{label}
            encoded_query = urllib.parse.quote(query, safe="")
            response = requests.get(
                f"{RDCODE_API_URL}/{lang}/ClinicalEntity/ApproximateName/{encoded_query}",
                timeout=self.timeout,
                headers=get_rdcode_headers(),
            )
            response.raise_for_status()
            data = response.json()

            # Parse results from API response
            results = []
            if isinstance(data, list):
                results = data
            elif isinstance(data, dict):
                # API returns a dict with entities
                results = data.get("entities", data.get("results", [data]))

            total_count = len(results)
            results = results[offset : offset + limit]
            next_offset = offset + len(results)
            has_more = next_offset < total_count

            return {
                "status": "success",
                "data": {
                    "results": results,
                    "count": len(results),
                    "total_count": total_count,
                    "offset": offset,
                    "has_more": has_more,
                    "next_offset": next_offset if has_more else None,
                    "query": query,
                    "language": lang,
                },
                "metadata": {
                    "source": "Orphanet RDcode API",
                    "query": query,
                    "truncated": has_more,
                },
            }

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return {
                    "status": "success",
                    "data": {"results": [], "query": query, "language": lang},
                    "metadata": {"note": "No diseases found matching the query"},
                }
            return {"status": "error", "error": f"HTTP error: {e.response.status_code}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _get_disease(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get disease details by ORPHA code.

        Args:
            arguments: Dict containing:

                - orpha_code: Orphanet disease code (e.g., 558, 166024)
                - lang: Language code (default: en)
        """
        orpha_code = arguments.get("orpha_code", "")
        if not orpha_code:
            return {
                "status": "error",
                "error": "Missing required parameter: orpha_code",
            }

        # Clean ORPHA code
        orpha_code = (
            str(orpha_code).replace("ORPHA:", "").replace("Orphanet:", "").strip()
        )
        lang = normalize_lang(arguments.get("lang", "en"))
        headers = get_rdcode_headers()

        result_data = {"ORPHAcode": orpha_code}

        try:
            # Get preferred name: /{lang}/ClinicalEntity/orphacode/{orphacode}/Name
            name_response = requests.get(
                f"{RDCODE_API_URL}/{lang}/ClinicalEntity/orphacode/{orpha_code}/Name",
                timeout=self.timeout,
                headers=headers,
            )
            name_response.raise_for_status()
            name_data = name_response.json()
            if isinstance(name_data, dict):
                result_data["Preferred term"] = name_data.get(
                    "Preferred term", _text(name_data.get("Name"))
                )
            else:
                result_data["Preferred term"] = str(name_data) if name_data else ""

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return {
                    "status": "error",
                    "error": f"Disease not found: ORPHA:{orpha_code}",
                }
            return {"status": "error", "error": f"HTTP error: {e.response.status_code}"}

        base = f"{RDCODE_API_URL}/{lang}/ClinicalEntity/orphacode/{orpha_code}"
        failed_parts = []

        def_data, failed = self._get_part(f"{base}/Definition", headers)
        if failed:
            failed_parts.append("Definition")
        elif isinstance(def_data, dict):
            result_data["Definition"] = _text(def_data.get("Definition"))
        elif def_data is not None:
            result_data["Definition"] = str(def_data)

        syn_data, failed = self._get_part(f"{base}/Synonym", headers)
        if failed:
            failed_parts.append("Synonyms")
        elif isinstance(syn_data, list):
            result_data["Synonyms"] = syn_data
        elif isinstance(syn_data, dict):
            result_data["Synonyms"] = syn_data.get(
                "Synonyms", syn_data.get("Synonym", [])
            )
        elif syn_data is not None:
            result_data["Synonyms"] = []

        if failed_parts:
            return {
                "status": "success",
                "data": result_data,
                "metadata": {
                    "source": "Orphanet RDcode API",
                    "orpha_code": orpha_code,
                    **_incomplete(failed_parts),
                },
            }

        return {
            "status": "success",
            "data": result_data,
            "metadata": {
                "source": "Orphanet RDcode API",
                "orpha_code": orpha_code,
            },
        }

    def _get_part(self, url: str, headers: Dict[str, str]) -> "tuple[Any, bool]":
        """Fetch one part of an answer; returns ``(payload, failed)``.

        Orphanet answers 404 when it holds no such part for the disease, so 404
        is ``(None, False)``. A timeout, any other status or a body that is not
        JSON is ``(None, True)``: the caller must not report it as absent.
        """
        try:
            response = requests.get(url, timeout=self.timeout, headers=headers)
            if response.status_code == 404:
                return None, False
            if response.status_code != 200:
                return None, True
            return response.json(), False
        except (requests.exceptions.RequestException, ValueError):
            return None, True

    def _lookup_orpha_name(self, orpha_code: str) -> "tuple[bool, str | None]":
        """Resolve an ORPHA code against the RDcode Name endpoint.

        Returns ``(code_exists, preferred_term)``. A 404 from this endpoint
        is the only signal that definitively means the ORPHA code itself is
        unknown -- every dataset-specific Orphadata endpoint 404s both for
        an unknown code AND for a real disease that simply has no record in
        that particular dataset. Anything other than a clean 200 leaves the
        preferred term as None; network errors and non-404 failures report
        ``(True, None)`` -- "can't tell, proceed" -- so a transient lookup
        failure never manufactures a false "disease not found".
        """
        try:
            response = requests.get(
                f"{RDCODE_API_URL}/EN/ClinicalEntity/orphacode/{orpha_code}/Name",
                timeout=self.timeout,
                headers=get_rdcode_headers(),
            )
        except requests.exceptions.RequestException:
            return True, None
        if response.status_code == 404:
            return False, None
        if response.status_code != 200:
            return True, None
        try:
            payload = response.json()
        except ValueError:
            return True, None
        if isinstance(payload, dict):
            return True, payload.get("Preferred term") or payload.get("Name") or None
        return True, None

    def _orpha_code_exists(self, orpha_code: str) -> bool:
        """True unless the RDcode Name endpoint definitively 404s for this
        ORPHA code -- i.e. the code itself doesn't exist, as opposed to a
        real disease that simply has no records for the data type being
        requested (genes/epidemiology/classification/etc. legitimately can
        be empty for a valid code). Network errors don't block the caller;
        they're treated as "can't tell, proceed" so a transient
        existence-check failure doesn't mask an otherwise-working request.
        """
        return self._lookup_orpha_name(orpha_code)[0]

    def _orpha_not_found_error(self, orpha_code: str) -> Optional[Dict[str, Any]]:
        """Standard "Disease not found" error payload if `orpha_code`
        doesn't exist, else None. Callers should `return` the result when
        it's not None."""
        if self._orpha_code_exists(orpha_code):
            return None
        return {"status": "error", "error": f"Disease not found: ORPHA:{orpha_code}"}

    def _extract_genes_from_associations(self, associations):
        """Extract gene info dicts from DisorderGeneAssociation list."""
        genes = []
        if not isinstance(associations, list):
            return genes
        for assoc in associations:
            gene_info = assoc.get("Gene", {})
            genes.append(
                {
                    "Symbol": _text(gene_info.get("Symbol")),
                    "Name": _text(gene_info.get("name")),
                    "GeneType": _text(gene_info.get("GeneType")),
                    "Locus": gene_info.get("Locus", []),
                    "AssociationType": _text(assoc.get("DisorderGeneAssociationType")),
                    "AssociationStatus": _text(assoc.get("DisorderGeneAssociationStatus")),
                    "SourceOfValidation": _text(assoc.get("SourceOfValidation")),
                    # The gene's other names. A disease-to-gene answer is
                    # looked up against other datasets by symbol, and a symbol
                    # that has been renamed matches nothing -- Orphadata lists
                    # the synonyms in the same record and the row dropped them.
                    "Synonyms": [
                        synonym
                        for synonym in (gene_info.get("Synonym") or [])
                        if isinstance(synonym, str) and synonym
                    ],
                    # Which external databases Orphadata cross-references the
                    # gene to, so the symbol can be resolved rather than
                    # matched.
                    "ExternalReferences": [
                        {
                            "Source": ref.get("Source"),
                            "Reference": ref.get("Reference"),
                        }
                        for ref in (gene_info.get("ExternalReference") or [])
                        if isinstance(ref, dict)
                    ],
                }
            )
        return genes

    def _fetch_genes_for_code(self, orpha_code, headers) -> "tuple[List[Dict], bool]":
        """Fetch gene associations for a single ORPHA code.

        Fix-R76A-1: returns (genes, failed) rather than just genes -- the
        caller's subtype-fallback search is deliberately triggered on an
        empty result regardless of cause (a parent ORPHA code often
        genuinely has zero direct gene entries by design, and retrying via
        a different endpoint is worth attempting even after a transient
        failure), so this still swallows the exception to keep that
        resilience behavior. But confirmed live this previously let a
        real API failure (rate limit, 5xx, timeout) end up reported as
        unconditional "status": "success" with "genes": [] -- clinically
        indistinguishable from "Orphadata has no gene curation for this
        disease." The caller uses `failed` to make that distinction
        honest in the final response instead of silently equating the two.
        """
        try:
            response = requests.get(
                f"{ORPHADATA_API_URL}/rd-associated-genes/orphacodes/{orpha_code}",
                timeout=self.timeout,
                headers=headers,
            )
            if response.status_code == 404:
                # Pre-existing, deliberate behavior (see
                # test_valid_code_with_no_data_still_returns_success_empty):
                # this endpoint 404s for a valid disease that simply has no
                # gene curation records -- confirmed empty, not a failure.
                return [], False
            if response.status_code != 200:
                return [], True
            results = response.json().get("data", {}).get("results", {})
            return (
                self._extract_genes_from_associations(
                    results.get("DisorderGeneAssociation", [])
                ),
                False,
            )
        except Exception:
            return [], True

    def _find_subtype_codes(
        self, disease_name: str, exclude_code: str, headers
    ) -> "tuple[List[Dict], bool]":
        """Find orphacodes whose name contains disease_name, excluding
        exclude_code. Returns (codes, failed) -- see _fetch_genes_for_code."""
        try:
            response = requests.get(
                f"{ORPHADATA_API_URL}/rd-associated-genes/orphacodes",
                timeout=self.timeout,
                headers=headers,
            )
            if response.status_code == 404:
                # Same precedent as _fetch_genes_for_code: this API 404s
                # for "no records", not just for genuinely missing routes.
                return [], False
            if response.status_code != 200:
                return [], True
            all_entries = response.json().get("data", {}).get("results", [])
            return (
                [
                    entry
                    for entry in all_entries
                    if _name_contains_disease(
                        _text(entry.get("Preferred term")), disease_name
                    )
                    and str(_text(entry.get("ORPHAcode"))) != str(exclude_code)
                ],
                False,
            )
        except Exception:
            return [], True

    def _get_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get genes associated with a rare disease.

        Strategy:

        1. Try direct Orphadata orphacode lookup for gene associations
        2. If not found (parent codes often lack direct entries), search for
           subtype entries whose name matches the disease name
        3. Fall back to gene name search as last resort

        Args:
            arguments: Dict containing:

                - orpha_code: Orphanet disease code
        """
        orpha_code = arguments.get("orpha_code", "")
        if not orpha_code:
            return {
                "status": "error",
                "error": "Missing required parameter: orpha_code",
            }

        orpha_code = (
            str(orpha_code).replace("ORPHA:", "").replace("Orphanet:", "").strip()
        )

        try:
            # Get disease name from RDcode API. This also serves as the
            # existence check: a 404 here means orpha_code itself is
            # invalid (not just "no genes for this disease"), so surface a
            # clear error instead of silently returning an empty gene list.
            disease_name = ""
            try:
                name_response = requests.get(
                    f"{RDCODE_API_URL}/EN/ClinicalEntity/orphacode/{orpha_code}/Name",
                    timeout=self.timeout,
                    headers=get_rdcode_headers(),
                )
            except requests.exceptions.RequestException:
                name_response = None
            if name_response is not None and name_response.status_code == 404:
                return {
                    "status": "error",
                    "error": f"Disease not found: ORPHA:{orpha_code}",
                }
            name_failed = name_response is None or name_response.status_code != 200
            if not name_failed:
                try:
                    name_data = name_response.json()
                    if isinstance(name_data, dict):
                        disease_name = name_data.get(
                            "Preferred term", _text(name_data.get("Name"))
                        )
                except ValueError:
                    name_failed = True

            failed_parts = ["disease_name"] if name_failed else []
            subtypes_not_queried = []
            subtype_sources = []
            orphadata_headers = {
                "Accept": "application/json",
                "User-Agent": "ToolUniverse/Orphanet",
            }

            # Strategy 1: Direct orphacode lookup via Orphadata
            genes, any_fetch_failed = self._fetch_genes_for_code(
                orpha_code, orphadata_headers
            )
            if any_fetch_failed:
                failed_parts.append(f"genes of ORPHA:{orpha_code}")
            # Without the name the subtypes cannot be looked up, so an empty
            # list is not a confirmed "no genes".
            if not genes and name_failed:
                any_fetch_failed = True

            # Strategy 2: If no genes found and we have a disease name, search
            # for subtypes in the Orphadata orphacodes list (parent codes like
            # "Marfan syndrome" 558 lack direct gene entries, but subtypes like
            # "Marfan syndrome type 1" 284963 have them). Attempted regardless
            # of *why* strategy 1 came up empty (genuine absence or a failed
            # request) -- it's a different endpoint and may succeed either way.
            if not genes and disease_name:
                matching_codes, subtype_search_failed = self._find_subtype_codes(
                    disease_name, orpha_code, orphadata_headers
                )
                any_fetch_failed = any_fetch_failed or subtype_search_failed
                if subtype_search_failed:
                    failed_parts.append("list of subtypes")
                existing_symbols = set()
                subtypes_not_queried = [
                    str(entry.get("ORPHAcode"))
                    for entry in matching_codes[_MAX_SUBTYPES:]
                ]
                for entry in matching_codes[:_MAX_SUBTYPES]:
                    sub_genes, sub_failed = self._fetch_genes_for_code(
                        entry.get("ORPHAcode"), orphadata_headers
                    )
                    any_fetch_failed = any_fetch_failed or sub_failed
                    if sub_failed:
                        failed_parts.append(
                            f"genes of subtype ORPHA:{entry.get('ORPHAcode')}"
                        )
                    if not sub_genes:
                        continue
                    subtype_sources.append(
                        {
                            "orpha_code": str(entry.get("ORPHAcode")),
                            "name": _text(entry.get("Preferred term")),
                        }
                    )
                    for g in sub_genes:
                        if g["Symbol"] not in existing_symbols:
                            genes.append(g)
                            existing_symbols.add(g["Symbol"])

            # Fix-R76A-1: an empty `genes` list must not be reported as an
            # unqualified success when it's actually because one or more
            # Orphadata requests failed (rate limit, 5xx, timeout) -- that's
            # clinically indistinguishable from "Orphadata has no gene
            # curation for this disease" otherwise. Only genuinely-confirmed
            # empty (every fetch succeeded, all returned zero genes) is a
            # clean success.
            if not genes and any_fetch_failed:
                return {
                    "status": "error",
                    "error": (
                        f"Could not confirm gene associations for ORPHA:{orpha_code} "
                        "-- one or more Orphadata requests failed. This is not "
                        "necessarily 'no genes known', just an incomplete lookup; "
                        "retry later."
                    ),
                }

            result_data = {
                "orpha_code": orpha_code,
                "disease_name": disease_name,
                "genes": genes,
            }
            if subtype_sources:
                result_data["subtype_sources"] = subtype_sources

            metadata = {
                "source": "Orphanet Orphadata API",
                "orpha_code": orpha_code,
            }
            if failed_parts:
                metadata.update(_incomplete(failed_parts))
            if subtypes_not_queried:
                metadata["subtypes_not_queried"] = subtypes_not_queried

            return {"status": "success", "data": result_data, "metadata": metadata}

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return {
                    "status": "success",
                    "data": {"orpha_code": orpha_code, "disease_name": "", "genes": []},
                    "metadata": {"note": "No gene associations found"},
                }
            return {"status": "error", "error": f"HTTP error: {e.response.status_code}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _fetch_hierarchy_relation(
        self, orpha_code: str, relation: str
    ) -> "tuple[Any, bool]":
        """Fetch PreferentialParent or PreferentialChildren for an ORPHA
        code. The API returns a plain string message (not a dict/list) for
        "no such relation" cases (e.g. a leaf disease has no children, a
        top-level category has no parent) on both 200 and 404 responses --
        normalize all of those to None so callers don't have to special-
        case string payloads. Returns ``(relation, failed)``."""
        payload, failed = self._get_part(
            f"{RDCODE_API_URL}/EN/ClinicalEntity/orphacode/{orpha_code}/{relation}",
            get_rdcode_headers(),
        )
        return (payload if isinstance(payload, (dict, list)) else None), failed

    def _get_classification(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get disease classification hierarchy.

        Args:
            arguments: Dict containing:

                - orpha_code: Orphanet disease code
                - lang: Language code (default: en)
        """
        orpha_code = arguments.get("orpha_code", "")
        if not orpha_code:
            return {
                "status": "error",
                "error": "Missing required parameter: orpha_code",
            }

        orpha_code = (
            str(orpha_code).replace("ORPHA:", "").replace("Orphanet:", "").strip()
        )
        lang = normalize_lang(arguments.get("lang", "en"))

        not_found = self._orpha_not_found_error(orpha_code)
        if not_found:
            return not_found

        try:
            # Use RDcode API: /{lang}/ClinicalEntity/orphacode/{orphacode}/Classification
            # This endpoint only lists which Orphanet classification SYSTEMS
            # the disease is filed under (e.g. "Orphanet classification of
            # rare respiratory diseases") -- it is NOT the parent/child
            # taxonomy tree the tool's own description promises. The real
            # hierarchy lives on two separate RDcode endpoints (confirmed
            # live via its OpenAPI spec: PreferentialParent /
            # PreferentialChildren), fetched here too so parent/child
            # relationships are actually returned.
            response = requests.get(
                f"{RDCODE_API_URL}/{lang}/ClinicalEntity/orphacode/{orpha_code}/Classification",
                timeout=self.timeout,
                headers=get_rdcode_headers(),
            )
            response.raise_for_status()
            data = response.json()

            parent, parent_failed = self._fetch_hierarchy_relation(
                orpha_code, "PreferentialParent"
            )
            children, children_failed = self._fetch_hierarchy_relation(
                orpha_code, "PreferentialChildren"
            )
            failed_parts = [
                part
                for part, failed in (
                    ("parent", parent_failed),
                    ("children", children_failed),
                )
                if failed
            ]

            return {
                "status": "success",
                "data": {
                    "orpha_code": orpha_code,
                    "parent": parent,
                    "children": children if isinstance(children, list) else [],
                    "member_of_classifications": data,
                },
                "metadata": {
                    "source": "Orphanet RDcode API",
                    "orpha_code": orpha_code,
                    **(_incomplete(failed_parts) if failed_parts else {}),
                },
            }

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return {
                    "status": "success",
                    "data": {
                        "orpha_code": orpha_code,
                        "parent": None,
                        "children": [],
                        "member_of_classifications": [],
                    },
                    "metadata": {"note": "No classification found"},
                }
            return {"status": "error", "error": f"HTTP error: {e.response.status_code}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _search_by_name(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Search for diseases by exact or partial name match.

        Args:
            arguments: Dict containing:

                - name: Disease name to search
                - exact: Whether to match exactly (default: False)
                - lang: Language code (default: en)
        """
        name = arguments.get("name") or arguments.get("query", "")
        if not name:
            return {
                "status": "error",
                "error": "Missing required parameter: name (or query)",
            }

        exact = arguments.get("exact", False)
        lang = normalize_lang(arguments.get("lang") or arguments.get("language", "en"))
        try:
            limit = int(arguments.get("limit", 20))
        except (TypeError, ValueError):
            limit = 20
        limit = max(1, min(limit, 200))
        try:
            offset = max(0, int(arguments.get("offset", 0)))
        except (TypeError, ValueError):
            offset = 0

        try:
            # URL encode the search name
            encoded_name = urllib.parse.quote(name, safe="")

            if exact:
                # For exact match, use FindbyName endpoint
                endpoint = (
                    f"{RDCODE_API_URL}/{lang}/ClinicalEntity/FindbyName/{encoded_name}"
                )
            else:
                # For partial match, use ApproximateName endpoint
                endpoint = f"{RDCODE_API_URL}/{lang}/ClinicalEntity/ApproximateName/{encoded_name}"

            response = requests.get(
                endpoint,
                timeout=self.timeout,
                headers=get_rdcode_headers(),
            )
            response.raise_for_status()
            data = response.json()

            # Parse results from response
            if isinstance(data, list):
                results = data
            elif isinstance(data, dict):
                # Single result or wrapped in dict
                results = data.get("entities", data.get("results", [data]))
            else:
                results = [data] if data else []

            total_count = len(results)
            results = results[offset : offset + limit]
            next_offset = offset + len(results)
            has_more = next_offset < total_count
            return {
                "status": "success",
                "data": {
                    "results": results,
                    "count": len(results),
                    "total": total_count,
                    "offset": offset,
                    "has_more": has_more,
                    "next_offset": next_offset if has_more else None,
                    "search_name": name,
                    "exact_match": exact,
                    "truncated": has_more,
                },
                "metadata": {
                    "source": "Orphanet RDcode API",
                    "name": name,
                },
            }

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return {
                    "status": "success",
                    "data": {
                        "results": [],
                        "count": 0,
                        "search_name": name,
                        "exact_match": exact,
                    },
                    "metadata": {"note": "No diseases found matching the name"},
                }
            return {"status": "error", "error": f"HTTP error: {e.response.status_code}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _get_phenotypes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get HPO phenotypes associated with a rare disease.

        Args:
            arguments: Dict containing:

                - orpha_code: Orphanet disease code (e.g., 558 for Marfan)
                - orpha_id: Alias for orpha_code
        """
        orpha_code = arguments.get("orpha_code") or arguments.get("orpha_id")
        if not orpha_code:
            return {
                "status": "error",
                "error": "Missing required parameter: orpha_code (or orpha_id)",
            }

        orpha_code = (
            str(orpha_code).replace("ORPHA:", "").replace("Orphanet:", "").strip()
        )

        try:
            response = requests.get(
                f"{ORPHADATA_API_URL}/rd-phenotypes/orphacodes/{orpha_code}",
                timeout=self.timeout,
                headers={
                    "Accept": "application/json",
                    "User-Agent": "ToolUniverse/Orphanet",
                },
            )
            response.raise_for_status()
            data = response.json()

            results = data.get("data", {}).get("results", {})
            disorder = results.get("Disorder", results)
            hpo_associations = disorder.get("HPODisorderAssociation", [])

            phenotypes = []
            for assoc in hpo_associations:
                hpo = assoc.get("HPO", {})
                phenotypes.append(
                    {
                        "hpo_id": _text(hpo.get("HPOId")),
                        "hpo_term": _text(hpo.get("HPOTerm")),
                        "frequency": _text(assoc.get("HPOFrequency")),
                        "diagnostic_criteria": assoc.get("DiagnosticCriteria"),
                    }
                )

            return {
                "status": "success",
                "data": {
                    "orpha_code": orpha_code,
                    "preferred_term": _text(disorder.get("Preferred term")),
                    "phenotypes": phenotypes,
                    "phenotype_count": len(phenotypes),
                },
                "metadata": {
                    "source": "Orphanet Orphadata API",
                    "orpha_code": orpha_code,
                },
            }

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                # Orphadata answers with a byte-identical 404 body
                # ({"error":{"code":404,"type":"Query not found"}}) for a
                # genuinely unknown ORPHA code AND for a real, current
                # disease that simply has no record in the rd-phenotypes
                # dataset. Confirmed live: ORPHA:1247 (Schistosomiasis)
                # 404s here, yet resolves fine on RDcode and on the
                # natural-history and ICD-mapping datasets. Blanket-
                # reporting "disease not found" was therefore a false
                # statement, and its advice to run Orphanet_search_diseases
                # sent the caller into a loop -- that search hands ORPHA:1247
                # straight back. Discriminate with the RDcode Name endpoint,
                # the same existence check the sibling operations already
                # use (Fix-R20D-1): it 200s for 1247 and 404s only for a
                # truly unknown code.
                code_exists, preferred_term = self._lookup_orpha_name(orpha_code)
                if not code_exists:
                    return {
                        "status": "error",
                        "error": f"Disease ORPHA:{orpha_code} not found. Use Orphanet_search_diseases to find a valid ORPHA code.",
                    }
                named = f" ({preferred_term})" if preferred_term else ""
                return {
                    "status": "error",
                    "error": (
                        f"No HPO phenotype annotations available for "
                        f"ORPHA:{orpha_code}{named}: Orphanet's rd-phenotypes "
                        "dataset holds no record for this code. The ORPHA code "
                        "itself is valid and current, so re-searching for it "
                        "will not help -- Orphanet curates phenotype "
                        "annotations for only a subset of its diseases. Other "
                        "Orphanet datasets may still cover this code: try "
                        "Orphanet_get_disease, Orphanet_get_natural_history, "
                        "Orphanet_get_epidemiology or Orphanet_get_icd_mapping."
                    ),
                }
            return {"status": "error", "error": f"HTTP error: {e.response.status_code}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _get_epidemiology(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get epidemiology data (prevalence) for a rare disease.

        Args:
            arguments: Dict containing:

                - orpha_code: Orphanet disease code
        """
        orpha_code = arguments.get("orpha_code", "")
        if not orpha_code:
            return {
                "status": "error",
                "error": "Missing required parameter: orpha_code",
            }

        orpha_code = (
            str(orpha_code).replace("ORPHA:", "").replace("Orphanet:", "").strip()
        )

        not_found = self._orpha_not_found_error(orpha_code)
        if not_found:
            return not_found

        try:
            response = requests.get(
                f"{ORPHADATA_API_URL}/rd-epidemiology/orphacodes/{orpha_code}",
                timeout=self.timeout,
                headers={
                    "Accept": "application/json",
                    "User-Agent": "ToolUniverse/Orphanet",
                },
            )
            response.raise_for_status()
            data = response.json()

            results = data.get("data", {}).get("results", {})
            prevalence_data = results.get("Prevalence", [])

            prevalences = []
            for p in prevalence_data:
                prevalences.append(
                    {
                        "type": _text(p.get("PrevalenceType")),
                        "class": _text(p.get("PrevalenceClass")),
                        "geographic": _text(p.get("PrevalenceGeographic")),
                        "qualification": _text(p.get("PrevalenceQualification")),
                        "mean_value": _text(p.get("ValMoy")),
                        "source": _text(p.get("Source")),
                        "validation_status": _text(p.get("PrevalenceValidationStatus")),
                    }
                )

            return {
                "status": "success",
                "data": {
                    "orpha_code": orpha_code,
                    "preferred_term": _text(results.get("Preferred term")),
                    "prevalences": prevalences,
                    "prevalence_count": len(prevalences),
                },
                "metadata": {
                    "source": "Orphanet Orphadata API",
                    "orpha_code": orpha_code,
                },
            }

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return {
                    "status": "success",
                    "data": {
                        "orpha_code": orpha_code,
                        "preferred_term": "",
                        "prevalences": [],
                        "prevalence_count": 0,
                    },
                    "metadata": {"note": "No epidemiology data found"},
                }
            return {"status": "error", "error": f"HTTP error: {e.response.status_code}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _get_natural_history(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get natural history data for a rare disease (age of onset, inheritance).

        Args:
            arguments: Dict containing:

                - orpha_code: Orphanet disease code
        """
        orpha_code = arguments.get("orpha_code", "")
        if not orpha_code:
            return {
                "status": "error",
                "error": "Missing required parameter: orpha_code",
            }

        orpha_code = (
            str(orpha_code).replace("ORPHA:", "").replace("Orphanet:", "").strip()
        )

        not_found = self._orpha_not_found_error(orpha_code)
        if not_found:
            return not_found

        try:
            response = requests.get(
                f"{ORPHADATA_API_URL}/rd-natural_history/orphacodes/{orpha_code}",
                timeout=self.timeout,
                headers={
                    "Accept": "application/json",
                    "User-Agent": "ToolUniverse/Orphanet",
                },
            )
            response.raise_for_status()
            data = response.json()

            results = data.get("data", {}).get("results", {})

            return {
                "status": "success",
                "data": {
                    "orpha_code": orpha_code,
                    "preferred_term": _text(results.get("Preferred term")),
                    "average_age_of_onset": results.get("AverageAgeOfOnset", []),
                    "type_of_inheritance": results.get("TypeOfInheritance", []),
                    "disorder_group": _text(results.get("DisorderGroup")),
                    "typology": _text(results.get("Typology")),
                },
                "metadata": {
                    "source": "Orphanet Orphadata API",
                    "orpha_code": orpha_code,
                },
            }

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return {
                    "status": "success",
                    "data": {
                        "orpha_code": orpha_code,
                        "preferred_term": "",
                        "average_age_of_onset": [],
                        "type_of_inheritance": [],
                        "disorder_group": "",
                        "typology": "",
                    },
                    "metadata": {"note": "No natural history data found"},
                }
            return {"status": "error", "error": f"HTTP error: {e.response.status_code}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _resolve_gene_symbol(self, symbol: str) -> Optional[str]:
        """Resolve a gene symbol (e.g. 'FBN1') to its full name (e.g. 'fibrillin 1').

        The Orphadata /genes/names/ endpoint only matches full gene names, not
        symbols.  When the caller passes a symbol, look it up in the gene list
        and return the full name so the name-search endpoint can find it.
        Returns None if no match is found; a failed request raises, because it
        says nothing about whether Orphanet holds the gene.
        """
        response = requests.get(
            f"{ORPHADATA_API_URL}/rd-associated-genes/genes?page=1",
            timeout=self.timeout,
            headers={
                "Accept": "application/json",
                "User-Agent": "ToolUniverse/Orphanet",
            },
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        results = response.json().get("data", {}).get("results", [])
        symbol_upper = symbol.upper()
        for gene in results:
            if (gene.get("symbol") or "").upper() == symbol_upper:
                return gene.get("name")
        return None

    def _get_gene_diseases(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get rare diseases associated with a gene name or symbol.

        The exact gene symbol is looked up first. Only a term that is not
        written as a symbol (e.g. 'fibrillin', 'huntingtin') is then searched
        for in gene names: that search matches any gene whose NAME contains the
        term, so CDK5 used to return the disease of CDK5RAP2 ("CDK5 regulatory
        subunit associated protein 2").

        Args:
            arguments: Dict containing:

                - gene_name: Gene symbol or name keyword (e.g., 'FBN1', 'fibrillin')
        """
        # Feature-83B-006: accept gene_symbol as alias for gene_name
        gene_name = arguments.get("gene_name") or arguments.get("gene_symbol", "")
        gene_name = str(gene_name or "").strip()
        if not gene_name:
            return {"status": "error", "error": "Missing required parameter: gene_name"}
        is_symbol = not arguments.get("gene_name") or bool(
            _GENE_SYMBOL.match(gene_name)
        )

        orphadata_headers = {
            "Accept": "application/json",
            "User-Agent": "ToolUniverse/Orphanet",
        }

        try:
            genes_url = f"{ORPHADATA_API_URL}/rd-associated-genes/genes"

            def fetch(path):
                return requests.get(
                    f"{genes_url}/{path}",
                    timeout=self.timeout,
                    headers=orphadata_headers,
                )

            # Orphadata stores symbols in upper case and matches them exactly.
            matched_by = "gene symbol"
            symbol = urllib.parse.quote(gene_name.upper(), safe="")
            response = fetch(f"symbols/{symbol}")
            if response.status_code == 404 and not is_symbol:
                matched_by = "gene name"
                response = fetch(f"names/{_encode_orphadata_gene_name(gene_name)}")
            if response.status_code == 404:
                full_name = self._resolve_gene_symbol(gene_name)
                if full_name:
                    matched_by = "gene symbol"
                    response = fetch(f"names/{_encode_orphadata_gene_name(full_name)}")

            response.raise_for_status()
            data = response.json()

            results = data.get("data", {}).get("results", [])

            diseases = []
            for result in results:
                disease_entry = {
                    "orpha_code": _text(result.get("ORPHAcode")),
                    "preferred_term": _text(result.get("Preferred term")),
                    "disorder_group": _text(result.get("DisorderGroup")),
                    "typology": _text(result.get("Typology")),
                    "genes": [],
                }
                for assoc in result.get("DisorderGeneAssociation", []):
                    gene_info = assoc.get("Gene", {})
                    disease_entry["genes"].append(
                        {
                            "symbol": _text(gene_info.get("Symbol")),
                            "name": _text(gene_info.get("name")),
                            "gene_type": _text(gene_info.get("GeneType")),
                            "locus": [
                                _text(loc.get("GeneLocus"))
                                for loc in gene_info.get("Locus", [])
                            ],
                            "association_type": assoc.get(
                                "DisorderGeneAssociationType", ""
                            ),
                            "association_status": assoc.get(
                                "DisorderGeneAssociationStatus", ""
                            ),
                        }
                    )
                diseases.append(disease_entry)

            return {
                "status": "success",
                "data": {
                    "gene_name": gene_name,
                    "diseases": diseases,
                    "disease_count": len(diseases),
                },
                "metadata": {
                    "source": "Orphanet Orphadata API",
                    "gene_name": gene_name,
                    "matched_by": matched_by,
                    **(
                        {
                            "note": (
                                f"'{gene_name}' is not a gene symbol in Orphanet; "
                                "these are the diseases of every gene whose name "
                                "contains it. Check 'genes' in each disease."
                            )
                        }
                        if matched_by == "gene name"
                        else {}
                    ),
                },
            }

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return {
                    "status": "success",
                    "data": {
                        "gene_name": gene_name,
                        "diseases": [],
                        "disease_count": 0,
                    },
                    "metadata": {
                        "note": (
                            f"No diseases found for gene '{gene_name}' in Orphanet. "
                            "If the gene symbol was recently renamed (e.g. "
                            "GBA→GBA1), try the current HGNC-approved symbol; to "
                            "search gene names, pass a word of the name as "
                            "gene_name (e.g. 'fibrillin')."
                        )
                    },
                }
            return {"status": "error", "error": f"HTTP error: {e.response.status_code}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _get_icd_mapping(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get ICD-10, ICD-11, OMIM, and SNOMED-CT cross-references for a rare disease.

        Args:
            arguments: Dict containing:

                - orpha_code: Orphanet disease code
                - coding_system: Which coding system to retrieve (icd10, icd11, omim, snomed). Default: all
                - lang: Language code (default: en)
        """
        orpha_code = arguments.get("orpha_code", "")
        if not orpha_code:
            return {
                "status": "error",
                "error": "Missing required parameter: orpha_code",
            }

        orpha_code = (
            str(orpha_code).replace("ORPHA:", "").replace("Orphanet:", "").strip()
        )
        coding_system = arguments.get("coding_system", "all").lower()
        lang = normalize_lang(arguments.get("lang", "en"))
        headers = get_rdcode_headers()

        mappings = {}

        coding_system_map = {
            "all": ["ICD10", "ICD11", "OMIM", "SNOMED-CT"],
            "icd10": ["ICD10"],
            "icd11": ["ICD11"],
            "omim": ["OMIM"],
            "snomed": ["SNOMED-CT"],
        }
        systems_to_query = coding_system_map.get(coding_system)
        if systems_to_query is None:
            return {
                "status": "error",
                "error": f"Unknown coding_system: {coding_system}. Supported: all, icd10, icd11, omim, snomed",
            }

        not_found = self._orpha_not_found_error(orpha_code)
        if not_found:
            return not_found

        failed_systems = []
        for system in systems_to_query:
            data, failed = self._get_part(
                f"{RDCODE_API_URL}/{lang}/ClinicalEntity/orphacode/{orpha_code}/{system}",
                headers,
            )
            if failed:
                # null, not []: [] means Orphanet holds no such code.
                failed_systems.append(system)
                mappings[system] = None
                continue
            mappings[system] = []
            if isinstance(data, dict):
                refs = data.get("References", data.get(f"Code {system}", []))
                if isinstance(refs, list):
                    mappings[system] = refs
                elif isinstance(refs, str):
                    mappings[system] = [{"code": refs}]
                else:
                    mappings[system] = [refs] if refs else []
            elif isinstance(data, list):
                mappings[system] = data

        if len(failed_systems) == len(systems_to_query):
            return {
                "status": "error",
                "error": (
                    f"Could not get the codes of ORPHA:{orpha_code}: every request "
                    f"to Orphanet failed ({', '.join(failed_systems)}). This does "
                    "not mean the disease has no codes; retry later."
                ),
            }

        return {
            "status": "success",
            "data": {
                "orpha_code": orpha_code,
                "mappings": mappings,
            },
            "metadata": {
                "source": "Orphanet RDcode API",
                "orpha_code": orpha_code,
                "coding_systems": systems_to_query,
                **(_incomplete(failed_systems) if failed_systems else {}),
            },
        }
