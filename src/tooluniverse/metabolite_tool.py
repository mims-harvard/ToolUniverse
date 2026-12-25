"""
Metabolite tools for ToolUniverse.

Replaces the broken HMDB direct API (blocked by Cloudflare).
Uses PubChem as the primary compound data source and CTD for
disease associations.

Broken HMDB API archived at: src/tooluniverse/data/broken_apis/hmdb_rest.json
"""

import re
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import requests
from typing import Any, Dict, List, Optional

from .base_tool import BaseTool
from .ctd_tool import CTDTool, _first_nested_value
from .tool_registry import register_tool

PUBCHEM_API = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
CTD_API = "https://ctdbase.org/tools/batchQuery.go"

# Regex to strip common stereochemistry prefixes so CTD can match the parent compound.
# Example: "Beta-D-Glucose" → "Glucose", "L-Alanine" → "Alanine", "L-Lactic Acid" → "Lactic Acid"
#
# Each stereo descriptor must be followed by its own separator ([-\s]+). This
# prevents over-stripping when the compound name itself starts with a stereo
# letter: "L-Lactic Acid" must strip only "L-" (→ "Lactic Acid"), NOT "L-L"
# (→ "actic Acid"). The trailing optional group only matches a *second*
# descriptor that is itself separator-terminated (e.g. the "D-" in "Beta-D-").
_STEREO_DESC = r"(?:alpha|beta|D|L|R|S|cis|trans|endo|exo)"
_STEREO_PREFIX = re.compile(
    rf"^{_STEREO_DESC}[-\s]+(?:{_STEREO_DESC}[-\s]+)?",
    re.IGNORECASE,
)

# CAS Registry Number pattern (e.g. 50-99-7)
_CAS_RE = re.compile(r"^\d{2,7}-\d{2}-\d$")


def _strip_stereo(name: str) -> str:
    """Remove leading stereochemistry descriptors from a compound name."""
    stripped = _STEREO_PREFIX.sub("", name).strip()
    return stripped if stripped and stripped != name else ""


def _cas_from_synonyms(synonyms: List[str]) -> Optional[str]:
    """Return the first CAS-style number (e.g. 50-99-7) from a synonyms list."""
    for s in synonyms:
        if _CAS_RE.match(s.strip()):
            return s.strip()
    return None


def _close_name(query: str, suggestion: str) -> bool:
    """Whether a PubChem autocomplete suggestion plausibly means ``query``.

    Autocomplete is fuzzy without limit: "zzznotachemical" suggests "EPA
    Pesticide Chemical Code 081003", which is magnesium trichloroacetate. A name
    that only contains the query ("propionyl-D5-L-carnitine HCl") is another one.
    """
    a, b = (re.sub(r"[^a-z0-9]", "", text.lower()) for text in (query, suggestion))
    if not a or not b:
        return False
    return b.startswith(a) or SequenceMatcher(None, a, b).ratio() >= 0.8


def _pubchem_get(url: str, timeout: int) -> Optional[Dict[str, Any]]:
    """GET a PubChem address; None when PubChem has no such record.

    PubChem says "not found" with 404 (400 for a malformed name). Anything else,
    503 "server busy" above all, is a failure and is raised, so that it is not
    reported as an unknown compound.
    """
    response = requests.get(url, timeout=timeout)
    if response.status_code == 200:
        return response.json()
    if response.status_code in (400, 404):
        return None
    raise requests.exceptions.HTTPError(
        f"PubChem answered HTTP {response.status_code}; try again later"
    )


class CTDBackendUnavailable(RuntimeError):
    """The CTD mirror could not be reached or is no longer served.

    Raised so that "the backend is gone" is never reported as "this compound has
    no disease associations" -- the two are indistinguishable to a caller once
    an empty list is returned as a success.
    """


@register_tool("MetaboliteTool")
class MetaboliteTool(BaseTool):
    """
    Tool for querying metabolite data via PubChem (compound info) and
    CTD (disease associations).  Accepts HMDB IDs, compound names, and
    PubChem CIDs.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout: int = tool_config.get("timeout", 30)
        self._ctd_label_resolver = CTDTool(
            {
                "name": "_metabolite_ctd_label_resolver",
                "fields": {"timeout": self.timeout},
            }
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation", "")
        if not operation:
            operation = self.get_schema_const_operation()

        if operation == "get_info":
            return self._get_info(arguments)
        elif operation == "search":
            return self._search(arguments)
        elif operation == "get_diseases":
            return self._get_diseases(arguments)
        return {
            "status": "error",
            "error": f"Unknown operation: {operation}. Supported: get_info, search, get_diseases",
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _extract_identifier(self, arguments: Dict[str, Any]) -> str:
        """Extract identifier from hmdb_id, compound_name, or pubchem_cid arguments."""
        identifier = (
            arguments.get("hmdb_id")
            or arguments.get("compound_name")
            or arguments.get("pubchem_cid")
            or ""
        )
        return str(identifier) if identifier else ""

    def _resolve_to_cid(
        self, identifier: str, details: Optional[Dict[str, Any]] = None
    ) -> Optional[int]:
        """
        Resolve an HMDB ID, compound name, or PubChem CID string to a CID integer.
        Returns None if there is no such compound. `details`, when given, receives
        `matched_name` if the name was only approximately matched, or
        `suggestions` if nothing was close enough.
        """
        if identifier.lstrip("-").isdigit():
            return int(identifier)

        # HMDB ID → PubChem via RegistryID cross-reference
        if identifier.upper().startswith("HMDB"):
            hmdb_id = identifier.upper()
            # Papers before 2017 use five digits; HMDB00122 is now HMDB0000122.
            hmdb_id = f"HMDB{hmdb_id[4:].strip(' :').zfill(7)}"
            payload = _pubchem_get(
                f"{PUBCHEM_API}/compound/xref/RegistryID/{hmdb_id}/cids/JSON",
                self.timeout,
            )
            cids = ((payload or {}).get("IdentifierList") or {}).get("CID") or []
            return cids[0] if cids else None

        # Compound name → PubChem CID (exact match first, then autocomplete fallback)
        cids = self._cids_for_name(identifier)
        if cids is not None:
            return cids[0] if cids else None
        # Autocomplete fallback for lipid classes and inexact names
        suggestions = self._autocomplete(identifier, 5)
        for suggestion in suggestions[:3]:
            if not _close_name(identifier, suggestion):
                continue
            cids = self._cids_for_name(suggestion)
            if cids:
                if details is not None:
                    details["matched_name"] = suggestion
                return cids[0]
        if details is not None:
            details["suggestions"] = suggestions
        return None

    def _cids_for_name(self, name: str) -> Optional[List[int]]:
        """CIDs PubChem files under a name, or None when it does not know it."""
        payload = _pubchem_get(
            f"{PUBCHEM_API}/compound/name/{requests.utils.quote(name, safe='')}/cids/JSON",
            self.timeout,
        )
        if payload is None:
            return None
        return payload.get("IdentifierList", {}).get("CID", [])

    def _autocomplete(self, text: str, limit: int) -> List[str]:
        """PubChem's compound name suggestions for a text."""
        payload = _pubchem_get(
            "https://pubchem.ncbi.nlm.nih.gov/rest/autocomplete/compound/"
            f"{requests.utils.quote(text, safe='')}/json?limit={limit}",
            self.timeout,
        )
        return ((payload or {}).get("dictionary_terms") or {}).get("compound") or []

    @staticmethod
    def _match_note(identifier: str, details: Dict[str, Any]) -> Dict[str, Any]:
        """Metadata saying that a name was matched only approximately."""
        matched = details.get("matched_name")
        if not matched:
            return {}
        return {
            "matched_name": matched,
            "note": (
                f"PubChem has no compound named '{identifier}'; the closest name, "
                f"'{matched}', was used. Check that it is the compound you mean."
            ),
        }

    def _unresolved(self, identifier: str, details: Dict[str, Any]) -> Dict[str, Any]:
        """The error for an identifier PubChem does not know."""
        message = f"Could not resolve '{identifier}' to a PubChem compound."
        if details.get("suggestions"):
            message += " Closest PubChem names: " + "; ".join(details["suggestions"])
        return {"status": "error", "error": message}

    def _get_properties(self, cid: int) -> Dict[str, Any]:
        """Fetch Title, IUPAC name, formula, weight, SMILES, InChIKey from PubChem."""
        payload = _pubchem_get(
            f"{PUBCHEM_API}/compound/cid/{cid}/property/"
            "Title,MolecularFormula,MolecularWeight,IsomericSMILES,InChIKey,IUPACName/JSON",
            self.timeout,
        )
        props = ((payload or {}).get("PropertyTable") or {}).get("Properties") or []
        # An unknown CID is answered with a row holding nothing but the CID.
        return props[0] if props and set(props[0]) != {"CID"} else {}

    def _get_synonyms(self, cid: int) -> List[str]:
        """Fetch all synonyms for a PubChem CID."""
        payload = _pubchem_get(
            f"{PUBCHEM_API}/compound/cid/{cid}/synonyms/JSON", self.timeout
        )
        info = ((payload or {}).get("InformationList") or {}).get("Information") or []
        return info[0].get("Synonym", []) if info else []

    def _ctd_diseases(
        self, chemical_term: str, filter_upstream: bool = True
    ) -> List[Dict[str, Any]]:
        """Query mydisease.info's cached CTD chemical-disease curation.

        CTD's own batchQuery.go answers again (see ctd_tool.py), and the
        standalone CTD_* tools query it directly; this method still reads the
        BioThings mydisease.info cache of the same chemical-disease curation,
        which needs no term resolution against CTD's chemical vocabulary.
        """
        safe = chemical_term.replace('"', "").replace("\\", "")
        # `_resolve_ctd_term` tries a CAS Registry Number candidate (from
        # PubChem synonyms) alongside plain names -- match it against the
        # right nested field rather than always searching by name.
        match_field = (
            "cas_registry_number" if _CAS_RE.match(chemical_term) else "chemical_name"
        )
<<<<<<< HEAD
        # A disease document lists every chemical related to the disease, so the
        # 76 documents that mention cholesterol weigh 3.7 MB; keeping only the
        # entries for this chemical leaves 30 kB. JMESPath compares case
        # exactly, hence the spellings, and the unfiltered retry below.
        spellings = dict.fromkeys(
            (
                chemical_term,
                chemical_term[:1].upper() + chemical_term[1:],
                chemical_term.lower(),
                chemical_term.title(),
                chemical_term.upper(),
            )
        )
        literals = [t.replace("\\", "\\\\").replace("'", "\\'") for t in spellings]
        # `[@][]` turns the single object of a disease with one chemical into a list.
        jmespath = "ctd.chemical_related_to_disease|[@][]|[?{}]".format(
            " || ".join(f"{match_field}=='{literal}'" for literal in literals)
        )
=======
>>>>>>> origin/fix/ctd-batchquery
        hits = []
        page_offset = 0
        page_size = 200
        while True:
            try:
                r = requests.get(
                    "https://mydisease.info/v1/query",
                    params={
                        "q": f'ctd.chemical_related_to_disease.{match_field}:"{safe}"',
                        "fields": (
                            "mondo.label,umls.mesh.preferred,"
                            "ctd.chemical_related_to_disease"
                        ),
                        "size": page_size,
                        "from": page_offset,
                        **({"jmespath": jmespath} if filter_upstream else {}),
                    },
                    headers={"Accept": "application/json"},
                    timeout=self.timeout,
                )
                r.raise_for_status()
            except requests.RequestException as exc:
                raise CTDBackendUnavailable(
                    f"mydisease.info is unavailable: {exc}"
                ) from exc
            try:
                payload = r.json()
            except ValueError as exc:
                raise CTDBackendUnavailable(
                    "mydisease.info answered with something other than JSON"
                ) from exc
            page_hits = payload.get("hits") or []
            hits.extend(page_hits)
            total_hits = int(payload.get("total", len(hits)))
            page_offset += len(page_hits)
            if not page_hits or page_offset >= total_hits:
                break

        rows = []
        for hit in hits:
            disease_id = hit.get("_id")
            disease_name = _first_nested_value(hit, "mondo", "label")
            disease_name_source = (
                "mydisease.mondo.label" if disease_name else "unresolved"
            )
<<<<<<< HEAD
            mesh_id = _first_nested_value(hit, "umls", "mesh", "preferred")
=======
            if not disease_name and disease_id:
                mesh_fallback = _first_nested_value(hit, "umls", "mesh", "preferred")
                disease_name, disease_name_source = (
                    self._ctd_label_resolver._resolve_ontology_label(
                        disease_id, mesh_fallback=mesh_fallback
                    )
                )
>>>>>>> origin/fix/ctd-batchquery
            # BioThings occasionally merges more than one source record onto
            # the same disease document, in which case `ctd` itself is a
            # list of sub-documents instead of a single dict -- see
            # ctd_tool.py's `_ctd_disease_entries` for the same handling.
            ctd_field = hit.get("ctd") or []
            ctd_docs = ctd_field if isinstance(ctd_field, list) else [ctd_field]
            entries = []
            for ctd_doc in ctd_docs:
                if not isinstance(ctd_doc, dict):
                    continue
                related = ctd_doc.get("chemical_related_to_disease") or []
                entries.extend(related if isinstance(related, list) else [related])
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                if (
                    str(entry.get(match_field, "")).strip().lower()
                    != chemical_term.strip().lower()
                ):
                    continue
                pubmed = entry.get("pubmed")
                pubmed_ids = (
                    pubmed if isinstance(pubmed, list) else ([pubmed] if pubmed else [])
                )
                rows.append(
                    {
                        "DiseaseName": disease_name,
                        "DiseaseNameSource": disease_name_source,
                        "_mesh_id": mesh_id,
                        "DiseaseID": disease_id,
                        "DirectEvidence": entry.get("direct_evidence"),
                        "PubMedIDs": [str(p) for p in pubmed_ids],
                        # WHICH chemical the match landed on. The lookup tries
                        # the title, a stereochemistry-stripped form, a CAS
                        # number and up to ten synonyms in turn, and reported
                        # only the term that worked -- not the CTD chemical it
                        # resolved to. The edge names it, so a caller can
                        # check that "GlcCer(d18:1/16:0)" really matched
                        # glucosylceramide and not something adjacent.
                        "ChemicalName": entry.get("chemical_name"),
                        "MeshChemicalID": entry.get("mesh_chemical_id"),
                        "CASRegistryNumber": entry.get("cas_registry_number"),
                        # `source` is the CTD table the edge came from,
                        # which is the closest thing these documents carry to
                        # a curated-against-inferred distinction.
                        "Source": entry.get("source"),
                    }
                )
        if hits and not rows and filter_upstream:
            return self._ctd_diseases(chemical_term, filter_upstream=False)
        return rows

    def _name_diseases(self, rows: List[Dict[str, Any]]) -> None:
        """Fill in missing disease names, for the rows about to be returned only.

        Each takes a lookup at MeSH or OLS. Doing it for every row found, one
        after the other, made a request for one disease of cholesterol take
        minutes.
        """
        unnamed = {
            row["DiseaseID"]: row.get("_mesh_id")
            for row in rows
            if row.get("DiseaseID") and not row.get("DiseaseName")
        }
        if not unnamed:
            return
        with ThreadPoolExecutor(max_workers=4) as pool:
            names = dict(
                zip(
                    unnamed,
                    pool.map(
                        lambda item: self._ctd_label_resolver._resolve_ontology_label(
                            item[0], mesh_fallback=item[1]
                        ),
                        unnamed.items(),
                    ),
                )
            )
        for row in rows:
            if row.get("DiseaseID") in names:
                row["DiseaseName"], row["DiseaseNameSource"] = names[row["DiseaseID"]]

    def _resolve_ctd_term(
        self, title: str, synonyms: List[str], tried=None
    ) -> tuple[str, List[Dict[str, Any]]]:
        """
        Try multiple name variants to find a CTD match.
        Returns (term_used, disease_rows).

        `tried`, when given a list, is filled with the variants actually
        attempted, which the caller reports: the search is not a lookup -- it
        walks the title, a stereochemistry-stripped form, a CAS number from
        the PubChem synonyms and up to ten synonyms -- so an empty result
        means all of them missed, which is a different statement from "this
        metabolite has no disease associations". Returned through an argument
        rather than a third tuple slot so the signature, and every test that
        patches this method, keeps working.
        """
        candidates = [title]
        stripped = _strip_stereo(title)
        if stripped:
            candidates.append(stripped)
        cas = _cas_from_synonyms(synonyms)
        if cas:
            candidates.append(cas)
        # Also try common synonyms (e.g. "glucosylceramide" when title is "GlcCer(d18:1/...)")
        for syn in synonyms[:10]:
            if syn and syn not in candidates and len(syn) < 50 and not syn[0].isdigit():
                candidates.append(syn)

        for index, term in enumerate(candidates):
            if tried is not None:
                tried.append(term)
            rows = self._ctd_diseases(term)
            if rows:
                return term, rows
        return candidates[0], []

    # ------------------------------------------------------------------
    # Operations
    # ------------------------------------------------------------------

    def _get_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get compound info for a metabolite by HMDB ID, compound name, or PubChem CID.
        Returns common name, IUPAC name, formula, weight, SMILES, InChIKey.
        """
        identifier = self._extract_identifier(arguments)
        if not identifier:
            return {
                "status": "error",
                "error": "Provide hmdb_id, compound_name, or pubchem_cid.",
            }
        try:
            details: Dict[str, Any] = {}
            cid = self._resolve_to_cid(identifier, details)
            if cid is None:
                return self._unresolved(identifier, details)
            props = self._get_properties(cid)
            if not props:
                return {
                    "status": "error",
                    "error": f"PubChem has no compound with CID {cid}.",
                }
            return {
                "status": "success",
                "data": {
                    "pubchem_cid": cid,
                    "name": props.get("Title"),
                    "iupac_name": props.get("IUPACName"),
                    "formula": props.get("MolecularFormula"),
                    "molecular_weight": props.get("MolecularWeight"),
                    "smiles": props.get("SMILES") or props.get("IsomericSMILES"),
                    "inchikey": props.get("InChIKey"),
                },
                "metadata": {
                    "source": "PubChem",
                    "pubchem_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}",
                    **self._match_note(identifier, details),
                },
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}

    def _search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Search for metabolites by name or molecular formula.
        Returns a resumable PubChem result page with name, formula, weight, SMILES.
        """
        query = arguments.get("query", "")
        if not query:
            return {"status": "error", "error": "Missing required parameter: query"}

        search_type = arguments.get("search_type", "name")
        limit = arguments.get("limit", 10)
        offset = arguments.get("offset", 0)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 50
        ):
            return {"status": "error", "error": "limit must be an integer from 1 to 50"}
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"status": "error", "error": "offset must be a non-negative integer"}
        try:
            total_results = 0
            result_set_complete = True
            selected_properties = None
            matched_names: List[str] = []
            if search_type == "formula":
                url = f"{PUBCHEM_API}/compound/fastformula/{requests.utils.quote(query)}/property/Title,MolecularFormula,MolecularWeight,CanonicalSMILES/JSON"
                payload = _pubchem_get(url, self.timeout)
                all_properties = ((payload or {}).get("PropertyTable") or {}).get(
                    "Properties"
                ) or []
                total_results = len(all_properties)
                selected_properties = all_properties[offset : offset + limit]
                cids_to_fetch = []
            else:
                # Try exact name first; fall back to PubChem keyword search on miss
                all_cids = self._cids_for_name(query)
                if all_cids is not None:
                    total_results = len(all_cids)
                    cids_to_fetch = all_cids[offset : offset + limit]
                else:
                    # Autocomplete does not expose an authoritative total, so label
                    # this candidate set as incomplete instead of implying its end is
                    # the end of all PubChem matches.
                    candidate_cids = []
                    for suggestion in self._autocomplete(
                        query, min(max(offset + limit, 5), 100)
                    ):
                        if not _close_name(query, suggestion):
                            continue
                        matched_names.append(suggestion)
                        candidate_cids.extend(
                            (self._cids_for_name(suggestion) or [])[:2]
                        )
                    candidate_cids = list(dict.fromkeys(candidate_cids))
                    total_results = len(candidate_cids)
                    cids_to_fetch = candidate_cids[offset : offset + limit]
                    result_set_complete = False

            results = []
            if selected_properties is not None:
                properties = selected_properties
            elif cids_to_fetch:
                cid_str = ",".join(str(c) for c in cids_to_fetch)
                prop_url = f"{PUBCHEM_API}/compound/cid/{cid_str}/property/Title,MolecularFormula,MolecularWeight,IsomericSMILES/JSON"
                payload = _pubchem_get(prop_url, self.timeout)
                properties = ((payload or {}).get("PropertyTable") or {}).get(
                    "Properties"
                ) or []
            else:
                properties = []
            for p in properties:
                results.append(
                    {
                        "pubchem_cid": p.get("CID"),
                        "name": p.get("Title"),
                        "formula": p.get("MolecularFormula"),
                        "molecular_weight": p.get("MolecularWeight"),
                        "smiles": (
                            p.get("SMILES")
                            or p.get("IsomericSMILES")
                            or p.get("ConnectivitySMILES")
                            or p.get("CanonicalSMILES")
                        ),
                    }
                )
            has_more = offset + len(results) < total_results
            return {
                "status": "success",
                "data": {
                    "query": query,
                    "results": results,
                    "count": len(results),
                    "total_count": total_results,
                },
                "metadata": {
                    "source": "PubChem",
                    "offset": offset,
                    "limit": limit,
                    "returned": len(results),
                    "total_results": total_results,
                    "has_more": has_more,
                    "next_offset": offset + len(results) if has_more else None,
                    "result_set_complete": result_set_complete,
                    **(
                        {}
                        if result_set_complete
                        else {
                            "matched_names": matched_names,
                            "note": (
                                f"PubChem has no compound named '{query}'"
                                + (
                                    "; these are compounds with similar names."
                                    if matched_names
                                    else " and no close name."
                                )
                            ),
                        }
                    ),
                },
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}

    def _get_diseases(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get curated disease associations for a metabolite.

        Accepts HMDB ID, compound name, or PubChem CID. Resolves to a
        PubChem compound, then queries CTD with multiple name variants
        (title, stereo-stripped, CAS number) to maximise CTD match rate.
        """
        identifier = self._extract_identifier(arguments)
        if not identifier:
            return {
                "status": "error",
                "error": "Provide hmdb_id, compound_name, or pubchem_cid.",
            }
        limit = arguments.get("limit", 50)
        offset = arguments.get("offset", 0)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            return {"status": "error", "error": "limit must be a positive integer"}
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"status": "error", "error": "offset must be a non-negative integer"}

        try:
            details: Dict[str, Any] = {}
            cid = self._resolve_to_cid(identifier, details)
            if cid is None:
                return self._unresolved(identifier, details)

            props = self._get_properties(cid)
            title = props.get("Title") or props.get("IUPACName", identifier)
            synonyms = self._get_synonyms(cid)

            # Prepend the original user input as the first candidate for CTD resolution
            # (e.g. "glucocerebroside" is recognized by CTD even if PubChem title is "GlcCer(d18:1/...)")
            if (
                identifier
                and not identifier.upper().startswith("HMDB")
                and not identifier.isdigit()
                and identifier != title
            ):
                synonyms = [identifier] + list(synonyms)
            terms_tried: List[str] = []
            term_used, rows = self._resolve_ctd_term(title, synonyms, terms_tried)
            page = rows[offset : offset + limit]
            self._name_diseases(page)
            diseases = [
                {
                    "disease_name": r.get("DiseaseName"),
                    "disease_name_source": r.get("DiseaseNameSource", "unresolved"),
                    "disease_id": r.get("DiseaseID"),
                    "disease_categories": r.get("DiseaseCategories"),
                    "direct_evidence": r.get("DirectEvidence"),
                    "pubmed_ids": (
                        r["PubMedIDs"].split("|")
                        if isinstance(r.get("PubMedIDs"), str)
                        else (r.get("PubMedIDs") or [])
                    ),
                    # WHICH chemical the match landed on. The lookup tries the
                    # title, a stereochemistry-stripped form, a CAS number and
                    # up to ten synonyms in turn, and reported only the term
                    # that worked -- not the CTD chemical it resolved to. A
                    # caller could not check that "GlcCer(d18:1/16:0)" matched
                    # glucosylceramide and not something adjacent.
                    "chemical_name": r.get("ChemicalName"),
                    "mesh_chemical_id": r.get("MeshChemicalID"),
                    "cas_registry_number": r.get("CASRegistryNumber"),
                    "source": r.get("Source"),
                }
                for r in page
            ]
            has_more = offset + len(diseases) < len(rows)
            unresolved_names = sum(
                1 for disease in diseases if not disease.get("disease_name")
            )

            return {
                "status": "success",
                "data": {
                    "identifier": identifier,
                    "compound_name": title,
                    "pubchem_cid": cid,
                    "ctd_query_term": term_used,
                    "ctd_terms_tried": terms_tried,
                    "disease_count": len(rows),
                    "distinct_disease_count": len({r.get("DiseaseID") for r in rows}),
                    "returned": len(diseases),
                    "offset": offset,
                    "limit": limit,
                    "has_more": has_more,
                    "next_offset": offset + len(diseases) if has_more else None,
                    "result_set_complete": offset == 0 and not has_more,
                    "unresolved_disease_name_count": unresolved_names,
                    "diseases": diseases,
                },
                "metadata": {
                    "source": "CTD (Comparative Toxicogenomics Database)",
                    "pubchem_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}",
                    **self._match_note(identifier, details),
                    "total_results": len(rows),
                    "returned": len(diseases),
                    "offset": offset,
                    "limit": limit,
                    "has_more": has_more,
                    "next_offset": offset + len(diseases) if has_more else None,
                    "result_set_complete": offset == 0 and not has_more,
                    "unresolved_disease_name_count": unresolved_names,
                },
            }
        except CTDBackendUnavailable as e:
            return {"status": "error", "error": str(e)}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
