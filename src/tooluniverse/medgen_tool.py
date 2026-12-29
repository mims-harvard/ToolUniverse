"""
MedGen API tool for ToolUniverse.

MedGen is an NCBI portal for medical genetics. It aggregates information from
multiple sources (OMIM, Orphanet, HPO, ClinVar, GTR, GeneReviews) to provide
a unified view of genetic conditions, associated genes, clinical features,
and modes of inheritance.

API: NCBI E-utilities (eutils.ncbi.nlm.nih.gov)
No authentication required (NCBI public access).

Documentation: https://www.ncbi.nlm.nih.gov/medgen/docs/
"""

import re
import requests
from typing import Any
from xml.etree import ElementTree

from .base_rest_tool import BaseRESTTool
from .http_utils import redact_url_secrets
from .ncbi_eutils_tool import esearch_query_disclosure
from .provider_rate_limit import enforce_provider_rate_limit
from .tool_registry import register_tool

EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


@register_tool("MedGenTool")
class MedGenTool(BaseRESTTool):
    """
    Tool for querying the NCBI MedGen database.

    Provides access to:
    - Search for genetic conditions/diseases
    - Get detailed condition summaries (definition, synonyms, genes, HPO features)
    - Map conditions to OMIM, Orphanet, SNOMED CT identifiers

    Uses NCBI E-utilities. No authentication required.
    """

    def __init__(self, tool_config: dict):
        super().__init__(tool_config)
        self.timeout = 30
        self.operation = tool_config.get("fields", {}).get("operation", "search")

    @property
    def api_key(self) -> str:
        """Resolve the NCBI API key for the active request."""
        return self.credential("NCBI_API_KEY") or ""

    def _ncbi_get(self, url: str, params: dict) -> requests.Response:
        """Rate-limited GET request to NCBI E-utilities."""
        api_key = self.api_key
        enforce_provider_rate_limit("ncbi", api_key, 10.0 if api_key else 3.0)
        if api_key:
            params["api_key"] = api_key
        resp = requests.get(url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        return resp

    def run(self, arguments: dict) -> dict:
        """Execute the MedGen API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"MedGen request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to NCBI. Check network connectivity.",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"MedGen error: {redact_url_secrets(str(e))}",
            }

    def _query(self, arguments: dict) -> dict:
        """Route to the appropriate operation."""
        op = self.operation
        if op == "search":
            return self._search(arguments)
        elif op == "get_condition":
            return self._get_condition(arguments)
        elif op == "get_clinical_features":
            return self._get_clinical_features(arguments)
        return {"status": "error", "error": f"Unknown operation: {op}"}

    def _search(self, arguments: dict) -> dict:
        """Search MedGen for genetic conditions by name or keyword."""
        query = arguments.get("query", "").strip()
        if not query:
            return {
                "status": "error",
                "error": "query parameter is required (e.g., 'cystic fibrosis', 'BRCA1').",
            }

        max_results = max(1, min(int(arguments.get("max_results", 10)), 50))
        start = max(0, int(arguments.get("start", 0)))

        params = {
            "db": "medgen",
            "term": query,
            "retmode": "json",
            "retmax": max_results,
            "retstart": start,
            # NCBI's own default is newest first.
            "sort": "relevance",
        }
        resp = self._ncbi_get(f"{EUTILS_BASE}/esearch.fcgi", params)
        search_data = resp.json()

        esearch_result = search_data.get("esearchresult", {})
        id_list = esearch_result.get("idlist", [])
        total_count = int(esearch_result.get("count", 0))

        # Fix-54A-1: medgen esearch drops phrases it cannot match and answers
        # the remainder, so ``metadata.query`` named a query that was not run.
        # Measured: "cystic fibrosis zzzqqqxyz nonexistentterm12345" returned
        # total_count 79 -- identical to "cystic fibrosis" alone -- with both
        # nonsense phrases in errorlist.phrasesnotfound and nothing surfaced.
        disclosure = esearch_query_disclosure(esearch_result, source="MedGen")

        if not id_list:
            metadata = {
                "query": query,
                "source": "NCBI MedGen",
            }
            if disclosure:
                metadata["query_disclosure"] = disclosure
            return {
                "status": "success",
                "data": {
                    "conditions": [],
                    "total_count": total_count,
                    "returned": 0,
                    "start": start,
                    "has_more": False,
                    "next_start": None,
                },
                "metadata": metadata,
            }

        # Fetch summaries for found IDs
        summary_params = {
            "db": "medgen",
            "id": ",".join(id_list),
            "retmode": "json",
        }
        sum_resp = self._ncbi_get(f"{EUTILS_BASE}/esummary.fcgi", summary_params)
        sum_data = sum_resp.json()

        results = sum_data.get("result", {})
        conditions = []
        for uid in id_list:
            entry = results.get(str(uid), {})
            if not isinstance(entry, dict):
                continue

            concept_meta = entry.get("conceptmeta", "")
            omim_ids = self._extract_omim(concept_meta)
            genes = self._extract_genes(concept_meta)

            definition_val = entry.get("definition", {})
            definition = (
                definition_val.get("value", "")
                if isinstance(definition_val, dict)
                else str(definition_val)
            )
            # Search rows cap the definition at 500 chars to keep the list
            # compact (the full text is on MedGen_get_condition), but the cut
            # was silent -- a caller could not tell a 500-char definition from
            # one that ends there. Disclose it per row.
            definition_truncated = bool(definition) and len(definition) > 500

            condition: dict[str, Any] = {
                "uid": uid,
                "concept_id": entry.get("conceptid"),
                "title": entry.get("title"),
                "definition": definition[:500] if definition else None,
                "definition_truncated": definition_truncated,
                "semantic_type": (
                    entry.get("semantictype", {}).get("value")
                    if isinstance(entry.get("semantictype"), dict)
                    else entry.get("semantictype")
                ),
                "omim_ids": omim_ids,
                "associated_genes": genes,
            }
            if definition_truncated:
                condition["definition_full_length"] = len(definition)
            conditions.append(condition)

        metadata = {
            "query": query,
            "source": "NCBI MedGen",
            "description": (
                "MedGen aggregates genetic condition data from OMIM, Orphanet, "
                "ClinVar, HPO, GTR, and GeneReviews."
            ),
        }
        if disclosure:
            metadata["query_disclosure"] = disclosure
        has_more = start + len(conditions) < total_count
        return {
            "status": "success",
            "data": {
                "conditions": conditions,
                "total_count": total_count,
                "returned": len(conditions),
                "start": start,
                "has_more": has_more,
                "next_start": start + len(conditions) if has_more else None,
            },
            "metadata": metadata,
        }

    def _get_condition(self, arguments: dict) -> dict:
        # Accept concept_id as alias for cui (UMLS CUI format like C0010674)
        if (
            not arguments.get("uid")
            and not arguments.get("cui")
            and arguments.get("concept_id")
        ):
            arguments = dict(arguments, cui=arguments["concept_id"])
        uid = arguments.get("uid", "").strip()
        cui = arguments.get("cui", "").strip()

        if not uid and not cui:
            return {
                "status": "error",
                "error": "Either uid (MedGen UID) or cui (UMLS CUI like C0010674) is required.",
            }

        # If CUI provided, search for it first
        if cui and not uid:
            search_params = {
                "db": "medgen",
                "term": f"{cui}[CUI]",
                "retmode": "json",
                "retmax": 1,
            }
            search_resp = self._ncbi_get(f"{EUTILS_BASE}/esearch.fcgi", search_params)
            id_list = search_resp.json().get("esearchresult", {}).get("idlist", [])
            if not id_list:
                return {
                    "status": "error",
                    "error": f"No MedGen entry found for CUI: {cui}",
                }
            uid = id_list[0]

        # Fetch full summary
        summary_params = {
            "db": "medgen",
            "id": uid,
            "retmode": "json",
        }
        resp = self._ncbi_get(f"{EUTILS_BASE}/esummary.fcgi", summary_params)
        data = resp.json()

        entry = data.get("result", {}).get(str(uid), {})
        if not isinstance(entry, dict) or "title" not in entry:
            return {
                "status": "error",
                "error": f"No MedGen entry found for UID: {uid}",
            }

        concept_meta = entry.get("conceptmeta", "")

        definition_val = entry.get("definition", {})
        definition = (
            definition_val.get("value", "")
            if isinstance(definition_val, dict)
            else str(definition_val)
        )

        # Parse rich metadata from conceptmeta XML
        omim_ids = self._extract_omim(concept_meta)
        genes = self._extract_genes(concept_meta)
        synonyms = self._extract_synonyms(concept_meta)
        cross_references = self._extract_cross_references(concept_meta)
        clinical_features = self._extract_clinical_features_from_meta(concept_meta)
        inheritance = self._extract_inheritance(concept_meta)

        condition_data: dict[str, Any] = {
            "uid": uid,
            "concept_id": entry.get("conceptid"),
            "title": entry.get("title"),
            "definition": definition,
            "semantic_type": (
                entry.get("semantictype", {}).get("value")
                if isinstance(entry.get("semantictype"), dict)
                else entry.get("semantictype")
            ),
            "omim_ids": omim_ids,
            # Equivalent identifiers in every vocabulary MedGen aggregates
            # (MeSH, OMIM, SNOMED CT, NCI Thesaurus, Orphanet/ORDO, MONDO,
            # GeneReviews), keyed by the source abbreviation.
            "cross_references": cross_references,
            "associated_genes": genes,
            "synonyms": synonyms,
            "synonym_count": len(synonyms),
            "modes_of_inheritance": inheritance,
            "clinical_features": clinical_features,
            "clinical_feature_count": len(clinical_features),
        }

        return {
            "status": "success",
            "data": condition_data,
            "metadata": {
                "uid": uid,
                "source": "NCBI MedGen",
                "description": (
                    "Detailed genetic condition information from MedGen including "
                    "genes, OMIM IDs, clinical features, and inheritance patterns."
                ),
            },
        }

    def _get_clinical_features(self, arguments: dict) -> dict:
        """Get HPO clinical features associated with a MedGen condition."""
        if (
            not arguments.get("uid")
            and not arguments.get("cui")
            and arguments.get("concept_id")
        ):
            arguments = dict(arguments, cui=arguments["concept_id"])
        uid = arguments.get("uid", "").strip()
        cui = arguments.get("cui", "").strip()

        if not uid and not cui:
            return {
                "status": "error",
                "error": "Either uid (MedGen UID) or cui (UMLS CUI) is required.",
            }

        # Resolve CUI to UID
        if cui and not uid:
            search_params = {
                "db": "medgen",
                "term": f"{cui}[CUI]",
                "retmode": "json",
                "retmax": 1,
            }
            search_resp = self._ncbi_get(f"{EUTILS_BASE}/esearch.fcgi", search_params)
            id_list = search_resp.json().get("esearchresult", {}).get("idlist", [])
            if not id_list:
                return {
                    "status": "error",
                    "error": f"No MedGen entry found for CUI: {cui}",
                }
            uid = id_list[0]

        # Get summary which contains clinical features in conceptmeta
        summary_params = {
            "db": "medgen",
            "id": uid,
            "retmode": "json",
        }
        resp = self._ncbi_get(f"{EUTILS_BASE}/esummary.fcgi", summary_params)
        data = resp.json()

        entry = data.get("result", {}).get(str(uid), {})
        if not isinstance(entry, dict) or "title" not in entry:
            return {
                "status": "error",
                "error": f"No MedGen entry found for UID: {uid}",
            }

        concept_meta = entry.get("conceptmeta", "")
        features = self._extract_clinical_features_from_meta(concept_meta)

        return {
            "status": "success",
            "data": {
                "condition_title": entry.get("title"),
                "condition_uid": uid,
                "clinical_features": features,
                "total_features": len(features),
            },
            "metadata": {
                "uid": uid,
                "source": "NCBI MedGen (HPO)",
                "description": (
                    "Clinical features (phenotypes) associated with this condition, "
                    "sourced from HPO. Includes HPO IDs and definitions."
                ),
            },
        }

    # --- Parsing helpers ---

    def _extract_omim(self, concept_meta: str) -> list[str]:
        """Extract OMIM IDs from conceptmeta XML."""
        omim_ids = []
        try:
            matches = re.findall(r"<MIM>(\d+)</MIM>", concept_meta)
            omim_ids = list(dict.fromkeys(matches))
        except Exception:
            pass
        return omim_ids

    def _extract_genes(self, concept_meta: str) -> list[dict]:
        """Extract associated genes from conceptmeta XML.

        The ``<Gene>`` element carries the gene's chromosome and cytogenetic
        band as attributes (e.g. CFTR ``chromosome="7" cytogen_loc="7q31.2"``);
        the previous two-group regex captured only the id and symbol and
        dropped the location, which is part of what a genetic-condition record
        is asked for.
        """
        genes = []
        try:
            matches = re.findall(r"<Gene([^>]*)>([^<]+)</Gene>", concept_meta)
            seen = set()
            for attrs, gene_name in matches:
                attr = dict(re.findall(r'(\w+)="([^"]*)"', attrs))
                gene_id = attr.get("gene_id")
                if not gene_id or gene_name in seen:
                    continue
                genes.append(
                    {
                        "gene_id": gene_id,
                        "symbol": gene_name,
                        "chromosome": attr.get("chromosome"),
                        "cytogenetic_location": attr.get("cytogen_loc"),
                    }
                )
                seen.add(gene_name)
        except Exception:
            pass
        return genes

    def _extract_cross_references(self, concept_meta: str) -> dict:
        """Group MedGen's source-vocabulary cross-references by database.

        MedGen's whole purpose is to unify one genetic condition across the
        vocabularies it aggregates. Its ``conceptmeta`` ``<Names>`` block
        carries, for the concept itself, the equivalent term in each source --
        MeSH, OMIM, SNOMED CT, NCI Thesaurus, Orphanet (ORDO), MONDO,
        GeneReviews -- each tagged with that source's own identifier. The
        synonym extraction flattened all of these into bare strings, discarding
        which vocabulary each came from and its code, so the SNOMED CT and
        Orphanet mappings named in this tool's own description never reached
        the caller.

        The authoritative source identifier is ``SDUI`` (e.g. MeSH 'D008382',
        Orphanet 'Orphanet_558', MONDO 'MONDO:0007947'); SNOMED CT and NCI omit
        ``SDUI`` and carry the code in ``SCUI`` ('19346006', 'C34807'). The
        ``CODE`` attribute holds an internal UMLS atom id for some sources and
        is not a usable cross-reference. Only the top-level ``<Names>`` block is
        read: the per-phenotype ``<Name>`` elements inside ``<ClinicalFeature>``
        describe other concepts and must not be mixed in.
        """
        xrefs: dict[str, list[str]] = {}
        try:
            names_block = re.search(r"<Names>(.*?)</Names>", concept_meta, re.DOTALL)
            if not names_block:
                return xrefs
            for attrs in re.findall(r"<Name([^>]*)>", names_block.group(1)):
                attr = dict(re.findall(r'(\w+)="([^"]*)"', attrs))
                sab = attr.get("SAB")
                if not sab:
                    continue
                code = attr.get("SDUI") or attr.get("SCUI")
                if not code:
                    continue
                # SCUI leaks a shared GTR concept id onto ORDO/MONDO atoms;
                # those rows carry the real id in SDUI, so a GTR-shaped value is
                # only ever correct under the GTR source itself.
                if code.startswith("GTRT") and sab != "GTR":
                    continue
                bucket = xrefs.setdefault(sab, [])
                if code not in bucket:
                    bucket.append(code)
        except Exception:
            pass
        return xrefs

    def _extract_synonyms(self, concept_meta: str) -> list[str]:
        """Extract synonym names from conceptmeta XML."""
        synonyms = []
        try:
            matches = re.findall(
                r'<Name[^>]*type="(?:syn|preferred)"[^>]*>([^<]+)</Name>', concept_meta
            )
            synonyms = list(dict.fromkeys(matches))
        except Exception:
            pass
        return synonyms

    def _extract_clinical_features_from_meta(self, concept_meta: str) -> list[dict]:
        """Extract clinical features from conceptmeta XML."""
        features = []
        try:
            # Parse ClinicalFeature elements
            pattern = (
                r'<ClinicalFeature[^>]*CUI="([^"]*)"[^>]*>'
                r".*?<Name>([^<]+)</Name>"
                r".*?<Definition>([^<]*)</Definition>"
                r".*?</ClinicalFeature>"
            )
            matches = re.findall(pattern, concept_meta, re.DOTALL)
            seen = set()
            for cui, name, definition in matches:
                if name not in seen:
                    # Extract HPO ID if available
                    hpo_match = re.search(
                        rf'<ClinicalFeature[^>]*CUI="{re.escape(cui)}"[^>]*SDUI="(HP:\d+)"',
                        concept_meta,
                    )
                    hpo_id = hpo_match.group(1) if hpo_match else None
                    features.append(
                        {
                            "name": name,
                            "cui": cui,
                            "hpo_id": hpo_id,
                            # The HPO definition is a single sentence; the old
                            # 300-char cap truncated the longer ones mid-word
                            # with no marker. Returned in full.
                            "definition": definition if definition else None,
                        }
                    )
                    seen.add(name)
        except Exception:
            pass
        return features

    def _extract_inheritance(self, concept_meta: str) -> list[str]:
        """Extract modes of inheritance from conceptmeta XML."""
        modes = []
        try:
            pattern = r"<ModeOfInheritance[^>]*>.*?<Name>([^<]+)</Name>.*?</ModeOfInheritance>"
            matches = re.findall(pattern, concept_meta, re.DOTALL)
            modes = list(dict.fromkeys(matches))
        except Exception:
            pass
        return modes
