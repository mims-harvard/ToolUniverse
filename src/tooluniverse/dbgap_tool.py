# dbgap_tool.py
"""
dbGaP (database of Genotypes and Phenotypes) tool for ToolUniverse.

dbGaP is NCBI's controlled-access archive of US genotype-phenotype
studies, the American counterpart to EGA. It dropped out of NCBI's
E-utilities entirely (the "gap" database no longer exists there) in favor
of a standards-based FHIR API, discovered by finding a "dbGaP FHIR" label
buried in the advanced-search page and following it to a live HAPI FHIR
server. Study metadata (title, condition, dataset/variable counts, release
date) is public even though the underlying genotype/phenotype data
requires Data Access Committee approval, mirroring EGA.

API: https://dbgap-api.ncbi.nlm.nih.gov/fhir/x1
No authentication required for metadata.
"""

import html
from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

DBGAP_FHIR_URL = "https://dbgap-api.ncbi.nlm.nih.gov/fhir/x1"

_CONTENT_EXTENSION_SUFFIXES = {
    "NumPhenotypeDatasets": "phenotype_dataset_count",
    "NumMolecularDatasets": "molecular_dataset_count",
    "NumVariables": "variable_count",
    "NumDocuments": "document_count",
    # Sibling counts the Content extension carries beside the four above.
    # NumSubjects/NumSamples are the study's size -- phs000681 has 2535 of
    # each -- which a researcher sizing a dataset needs and which was dropped.
    "NumAnalyses": "analysis_count",
    "NumSubjects": "subject_count",
    "NumSamples": "sample_count",
    "NumSubStudies": "substudy_count",
}


# dbGaP's FHIR CodeableConcepts expand every MeSH term into its entry
# terms, so phs000681's 34 `condition` entries are ONE real coding --
# D003924, "Diabetes Mellitus, Type 2" -- and 32 synonym rows whose own
# "code" is a sentence ("D003924 entry term: Adult-Onset Diabetes Mellitus").
# `_unique_texts` already drops the duplicate text; this keeps the coding
# that is an identifier and leaves the pseudo-codings out.
_ENTRY_TERM_SYSTEM_MARKER = "MeshEntryTerm"


def _concept_codes(
    codeable_concepts: List[Dict[str, Any]], limit: int = 10
) -> List[Dict[str, Any]]:
    """The real codings of a CodeableConcept list, entry terms excluded.

    A study's condition as free text cannot be joined to anything; MeSH
    D003924 can, and it was the one thing in those 34 entries that was an
    identifier.
    """
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for concept in codeable_concepts or []:
        for coding in concept.get("coding") or []:
            if not isinstance(coding, dict):
                continue
            system = coding.get("system") or ""
            if _ENTRY_TERM_SYSTEM_MARKER in system:
                continue
            code = coding.get("code")
            if not code or (system, code) in seen:
                continue
            seen.add((system, code))
            out.append(
                {
                    "system": system or None,
                    "code": code,
                    "display": coding.get("display"),
                }
            )
            if len(out) >= limit:
                return out
    return out


def _unique_texts(
    codeable_concepts: List[Dict[str, Any]], limit: int = 10
) -> List[str]:
    """Dedupe FHIR CodeableConcept.text values (MeSH synonym expansion
    otherwise produces dozens of near-duplicate entries per condition)."""
    seen: List[str] = []
    for concept in codeable_concepts or []:
        text = concept.get("text")
        if text and text not in seen:
            seen.append(text)
        if len(seen) >= limit:
            break
    return seen


def _extension_value(extensions: List[Dict[str, Any]], suffix: str) -> Any:
    for ext in extensions or []:
        if ext.get("url", "").endswith(suffix):
            for key in ("valueUrl", "valueDate", "valueString", "valueCount"):
                if key in ext:
                    value = ext[key]
                    return value.get("value") if isinstance(value, dict) else value
    return None


def _content_counts(extensions: List[Dict[str, Any]]) -> Dict[str, Any]:
    for ext in extensions or []:
        if ext.get("url", "").endswith("ResearchStudy-Content"):
            return {
                field: _extension_value(ext.get("extension") or [], suffix)
                for suffix, field in _CONTENT_EXTENSION_SUFFIXES.items()
            }
    return {field: None for field in _CONTENT_EXTENSION_SUFFIXES.values()}


def _nested_codings(
    extensions: List[Dict[str, Any]], outer_suffix: str, inner_suffix: str
) -> List[Dict[str, Any]]:
    """Codings carried by a nested dbGaP extension (consent groups, molecular
    data types, markersets).

    Each is a top-level extension whose inner extensions hold either a direct
    ``valueCoding`` (StudyConsents) or a ``valueCodeableConcept`` with a
    ``coding`` list (MolecularDataTypes, StudyMarkersets). These describe what
    consent a study requires and what data it holds -- the facts that decide
    whether a controlled-access study is worth applying for -- and none of
    them reached the caller.
    """
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for ext in extensions or []:
        if not ext.get("url", "").endswith(outer_suffix):
            continue
        for inner in ext.get("extension") or []:
            if not inner.get("url", "").endswith(inner_suffix):
                continue
            codings: List[Dict[str, Any]] = []
            if isinstance(inner.get("valueCoding"), dict):
                codings = [inner["valueCoding"]]
            elif isinstance(inner.get("valueCodeableConcept"), dict):
                codings = inner["valueCodeableConcept"].get("coding") or []
            for coding in codings:
                if not isinstance(coding, dict):
                    continue
                code = coding.get("code")
                if not code or code in seen:
                    continue
                seen.add(code)
                out.append({"code": code, "display": coding.get("display")})
    return out


def _computed_ancestry(extensions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The computed-ancestry breakdown: per population, how many subjects.

    phs000681 is EUR 1312, AFR ..., etc. For a genotype-phenotype archive the
    ancestry composition is first-order study metadata, and the whole
    extension was dropped.
    """
    out: List[Dict[str, Any]] = []
    for ext in extensions or []:
        if not ext.get("url", "").endswith("ResearchStudy-ComputedAncestry"):
            continue
        for count_ext in ext.get("extension") or []:
            if not count_ext.get("url", "").endswith(
                "ComputedAncestry-AncestryCount"
            ):
                continue
            ancestry = None
            count = None
            for sub in count_ext.get("extension") or []:
                url = sub.get("url", "")
                if url.endswith("AncestryCount-Ancestry"):
                    vcc = sub.get("valueCodeableConcept") or {}
                    for coding in vcc.get("coding") or []:
                        if isinstance(coding, dict) and coding.get("code"):
                            ancestry = coding["code"]
                            break
                elif url.endswith("AncestryCount-Count"):
                    value = sub.get("valueCount")
                    count = (
                        value.get("value") if isinstance(value, dict) else value
                    )
            if ancestry is not None or count is not None:
                out.append({"ancestry": ancestry, "count": count})
    return out


def _study_version(identifiers: List[Dict[str, Any]]) -> Any:
    """The versioned dbGaP accession (e.g. phs000681.v2.p1).

    The resource ``id`` is the unversioned 'phs000681'; the version and
    participant-set suffix live in ``identifier`` and matter because consent
    groups and dataset counts are stated against a specific version.
    """
    for ident in identifiers or []:
        if isinstance(ident, dict) and ident.get("value"):
            return ident["value"]
    return None


def _sponsor(study: Dict[str, Any]) -> Any:
    """The study's sponsoring organization (name + FHIR reference)."""
    sponsor = study.get("sponsor")
    if isinstance(sponsor, dict) and (
        sponsor.get("display") or sponsor.get("reference")
    ):
        return {
            "display": sponsor.get("display"),
            "reference": sponsor.get("reference"),
        }
    return None


@register_tool("DbGaPTool")
class DbGaPTool(BaseTool):
    """
    Tool for searching and resolving dbGaP study metadata via its FHIR API.

    Supports searching studies by title keyword, and fetching one study's
    full public metadata (condition, dataset/variable counts, consent
    groups, release date) by its phs accession.

    No authentication required for metadata.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "search_studies"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the dbGaP FHIR lookup."""
        try:
            if self.operation == "search_studies":
                return self._search_studies(arguments)
            if self.operation == "get_study":
                return self._get_study(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"dbGaP request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to dbGaP. Check network.",
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {"status": "error", "error": f"dbGaP returned HTTP {code}"}
        except ValueError:
            return {"status": "error", "error": "dbGaP returned a non-JSON response"}
        except Exception as e:
            return {"status": "error", "error": f"Error querying dbGaP: {str(e)}"}

    def _search_studies(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search dbGaP studies by title keyword."""
        query = " ".join((arguments.get("query") or "").split())
        if not query:
            return {
                "status": "error",
                "error": "query is required, e.g. 'diabetes' or 'autism'.",
            }

        limit = arguments.get("limit")
        if not isinstance(limit, int) or limit <= 0:
            limit = 25
        limit = min(limit, 100)

        # A bare `title` matches only titles that BEGIN with the text: 2 studies
        # for "diabetes" where `:contains` finds 51. dbGaP stores titles with HTML
        # entities ("Alzheimer&#39;s"), and FHIR reads a bare comma as "or".
        text = query.replace("&", "&amp;").replace("'", "&#39;")
        for special in ("\\", ",", "$", "|"):
            text = text.replace(special, "\\" + special)
        response = requests.get(
            f"{DBGAP_FHIR_URL}/ResearchStudy",
            params={"title:contains": text, "_count": limit},
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("resourceType") != "Bundle":
            return {
                "status": "error",
                "error": "dbGaP did not answer with a list of studies, so this says "
                "nothing about which studies exist. Try again later.",
            }
        entries = payload.get("entry") or []

        if not entries:
            return {
                "status": "error",
                "error": f"No dbGaP study has '{query}' in its title. The words must "
                "stand in the title together and in this order; try one word.",
            }

        rows = []
        for entry in entries:
            study = entry.get("resource") or {}
            rows.append(
                {
                    "phs_id": study.get("id"),
                    "title": html.unescape(study.get("title") or "") or None,
                    "status": study.get("status"),
                    "conditions": _unique_texts(study.get("condition"), limit=5),
                    # The MeSH coding behind those strings, so a hit can be
                    # joined to an ontology rather than only read.
                    "condition_codes": _concept_codes(
                        study.get("condition"), limit=5
                    ),
                }
            )

        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "query": query,
                "total_matching": payload.get("total"),
                "returned": len(rows),
                "note": "phs_id is what get_study expects for the full "
                "record.",
                "source": "dbGaP (NCBI)",
            },
        }

    def _get_study(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch one dbGaP study's full public metadata by phs accession."""
        phs_id = (arguments.get("phs_id") or "").strip()
        if not phs_id:
            return {
                "status": "error",
                "error": "phs_id is required, e.g. 'phs000681'. Use "
                "search_studies to find one.",
            }

        response = requests.get(
            f"{DBGAP_FHIR_URL}/ResearchStudy/{phs_id}", timeout=self.timeout
        )
        if response.status_code == 404:
            return {
                "status": "error",
                "error": f"No dbGaP study with accession '{phs_id}'.",
            }
        response.raise_for_status()
        study = response.json()
        if not isinstance(study, dict) or study.get("resourceType") != "ResearchStudy":
            return {
                "status": "error",
                "error": "dbGaP did not answer with a study record. Try again later.",
            }
        extensions = study.get("extension") or []

        return {
            "status": "success",
            "data": {
                "phs_id": study.get("id"),
                "title": html.unescape(study.get("title") or "") or None,
                "status": study.get("status"),
                "description": study.get("description"),
                "study_version": _study_version(study.get("identifier")),
                "conditions": _unique_texts(study.get("condition")),
                "condition_codes": _concept_codes(study.get("condition")),
                "keywords": _unique_texts(study.get("keyword")),
                "keyword_codes": _concept_codes(study.get("keyword")),
                # Top-level FHIR study-design category, e.g. "Clinical Trial".
                "study_design": _unique_texts(study.get("category")),
                "sponsor": _sponsor(study),
                # Which consent each access group requires (e.g. DS-DHD-IRB):
                # the defining attribute of a controlled-access study.
                "consent_groups": _nested_codings(
                    extensions, "ResearchStudy-StudyConsents", "StudyConsent"
                ),
                # What molecular data the study holds, e.g. "SNP Genotypes
                # (Array)" -- the substance behind molecular_dataset_count.
                "molecular_data_types": _nested_codings(
                    extensions,
                    "ResearchStudy-MolecularDataTypes",
                    "MolecularDataType",
                ),
                "markersets": _nested_codings(
                    extensions, "ResearchStudy-StudyMarkersets", "StudyMarkerset"
                ),
                "computed_ancestry": _computed_ancestry(extensions),
                "study_overview_url": _extension_value(
                    extensions, "StudyOverviewUrl"
                ),
                "release_date": _extension_value(extensions, "ReleaseDate"),
                **_content_counts(extensions),
            },
            "metadata": {
                "phs_id": phs_id,
                "note": "Metadata only; the underlying genotype/phenotype "
                "data requires Data Access Committee approval.",
                "source": "dbGaP (NCBI)",
            },
        }
