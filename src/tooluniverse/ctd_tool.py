"""CTD (Comparative Toxicogenomics Database) tool.

Backend: CTD's own batchQuery.go, which answers plain TSV reports again
(checked live 2026-12-24 for all five directions; it had been served an
altcha proof-of-work page, and this integration was rewritten twice -- RENCI
Automat, then BioThings mydisease.info -- while that lasted). The gene-disease
and both gene-chemical directions exist only here, so they were unavailable
until CTD answered again.

mydisease.info remains as the fallback for the chemical-disease direction: it
indexes a cached copy of that one curation under
`ctd.chemical_related_to_disease`. It is slower (one request per page of
matching disease documents, about a minute for a well-studied chemical,
against under a second from CTD) and it carries no gene fields at all, so it
cannot stand in for the other directions. If CTD stops answering again, the
anti-robot page is detected (a report always begins with a '#' header line)
and reported as "CTD did not answer", never as "no associations".
"""

import re
import requests
from typing import Any, Dict, List, Optional

from .base_tool import BaseTool
from .generic_drug_name import retry_with_generic_name
from .tool_registry import register_tool

MYDISEASE_BASE = "https://mydisease.info/v1"
HEADERS = {"Accept": "application/json", "User-Agent": "ToolUniverse CTDTool"}
DATA_SOURCE = "mydisease.info (BioThings) cache of CTD chemical-disease curation"

_MESH_ID_RE = re.compile(r"^[CD]\d{6,9}$")  # C=supplementary concept, D=descriptor
_CAS_RN_RE = re.compile(r"^\d{1,7}-\d{2}-\d$")
_MONDO_RE = re.compile(r"^MONDO:\d+$", re.IGNORECASE)
_OLS_BASE = "https://www.ebi.ac.uk/ols4/api"
_MESH_LOOKUP = "https://id.nlm.nih.gov/mesh/lookup/details"

CTD_BATCH_QUERY = "https://ctdbase.org/tools/batchQuery.go"
CTD_SOURCE = "CTD batchQuery (ctdbase.org)"
_CTD_NOT_FOUND = "[Object not found]"
_CTD_NO_DATA = "[No associated data found]"

# CTD answers a gene id as a bare number; these are the prefixes the tools' own
# answers carry, so a caller pasting one back must be understood.
_ID_PREFIXES = ("ncbigene:", "ncbi:", "entrez:", "mesh:", "cas:")

# Species, as a caller is likely to name them, against CTD's own Organism field.
_ORGANISM_ALIASES = {
    "human": "homo sapiens",
    "humans": "homo sapiens",
    "mouse": "mus musculus",
    "mice": "mus musculus",
    "murine": "mus musculus",
    "rat": "rattus norvegicus",
    "rats": "rattus norvegicus",
    "zebrafish": "danio rerio",
    "fruit fly": "drosophila melanogaster",
    "worm": "caenorhabditis elegans",
    "c. elegans": "caenorhabditis elegans",
    "yeast": "saccharomyces cerevisiae",
    "pig": "sus scrofa",
    "chicken": "gallus gallus",
    "rabbit": "oryctolagus cuniculus",
    "cow": "bos taurus",
    "dog": "canis lupus familiaris",
}

# CTD writes an interaction as degree^kind, e.g. "decreases^expression".
_ACTION_DIRECTION = {"increases": "increased", "decreases": "decreased"}

_CTD_NO_ANSWER = (
    "CTD did not answer (ctdbase.org unreachable, or serving its anti-robot "
    "page instead of a report), so this could not be retrieved. That is not "
    "evidence of no association."
)
_GENE_CHEMICAL_UNAVAILABLE = _CTD_NO_ANSWER
_GENE_CHEMICAL_SUGGESTION = (
    "Retry. For an independent view of drug-gene relations use "
    "DGIdb_get_drug_gene_interactions, or ChEMBL/OpenTargets for "
    "target-compound bioactivity."
)
_CHEMICAL_NAME_SUGGESTION = (
    "CTD's canonical chemical names are MeSH chemical names, so a common "
    "trade name or an informally worded synonym can miss even when the "
    "substance is covered. Retry with the MeSH descriptor/supplementary "
    "concept name, a MeSH chemical ID (e.g. 'D002857', optionally prefixed "
    "'MESH:'), or a CAS Registry Number. ChEBI_search or "
    "PubChem name lookups can resolve a synonym to a canonical name first."
)


def _term_and_prefix(term: str) -> tuple:
    """Split a 'PREFIX:value' CURIE into (prefix, value); else (None, term)."""
    if ":" in term:
        prefix, _, value = term.partition(":")
        return prefix.upper(), value
    return None, term


def _chemical_match_field(term: str) -> tuple:
    """Pick which mydisease.info nested field to match a chemical term against.

    Returns (field_name, value). CTD's own chemical identifiers are MeSH IDs
    and CAS Registry Numbers; anything else is matched by name.
    """
    prefix, value = _term_and_prefix(term)
    if prefix in ("MESH", "MESH_CHEM"):
        return "mesh_chemical_id", value
    if prefix == "CAS":
        return "cas_registry_number", value
    if _MESH_ID_RE.match(term):
        return "mesh_chemical_id", term
    if _CAS_RN_RE.match(term):
        return "cas_registry_number", term
    return "chemical_name", term


def _first_nested_value(value: Any, *keys: str) -> Any:
    """Return the first scalar at a path through BioThings dict/list merges."""
    values = [value]
    for key in keys:
        next_values = []
        for item in values:
            if isinstance(item, dict):
                child = item.get(key)
                next_values.extend(child if isinstance(child, list) else [child])
            elif isinstance(item, list):
                next_values.extend(item)
        values = [item for item in next_values if item is not None]
    return next((item for item in values if not isinstance(item, (dict, list))), None)


@register_tool("CTDTool")
class CTDTool(BaseTool):
    """Query CTD curated chemical-disease relationships via mydisease.info."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        fields = tool_config.get("fields") or {}
        self.input_type = fields.get("input_type", "chem")
        self.report_type = fields.get("report_type", "genes_curated")
        self.timeout = int(fields.get("timeout", 30))
        self._disease_label_cache: Dict[str, tuple[Optional[str], str]] = {}

    @retry_with_generic_name
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"mydisease.info timed out after {self.timeout}s",
                "metadata": {"backend": DATA_SOURCE},
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to mydisease.info. Check network.",
                "metadata": {"backend": DATA_SOURCE},
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"mydisease.info HTTP error: {e.response.status_code}",
                "metadata": {"backend": DATA_SOURCE},
            }
        except Exception as e:  # noqa: BLE001
            return {
                "status": "error",
                "error": f"Unexpected error querying mydisease.info: {e}",
                "metadata": {"backend": DATA_SOURCE},
            }

    # -- internals -----------------------------------------------------------

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        input_terms = (
            arguments.get("input_terms")
            or arguments.get("query")
            or arguments.get("gene_symbol")
            or arguments.get("chemical_name")
            or arguments.get("disease_name")
            or ""
        ).strip()
        if not input_terms:
            return {"status": "error", "error": "input_terms parameter is required"}
        for prefix in _ID_PREFIXES:
            if input_terms.lower().startswith(prefix):
                input_terms = input_terms[len(prefix) :].strip()
                break

        input_type = arguments.get("input_type", self.input_type)
        report_type = arguments.get("report_type", self.report_type)
        metadata = {
            "backend": DATA_SOURCE,
            "input_terms": input_terms,
            "input_type": input_type,
            "report_type": report_type,
        }

        if (input_type, report_type) == ("gene", "diseases_curated"):
            return self._gene_to_diseases(input_terms, metadata, arguments)

        if (input_type, report_type) in (
            ("chem", "genes_curated"),
            ("gene", "chems_curated"),
        ):
            return self._chemical_gene_interactions(
                input_type, input_terms, metadata, arguments
            )

        if input_type == "chem" and report_type == "diseases_curated":
            direct = self._curated_diseases_from_ctd(
                "chem", input_terms, metadata, arguments
            )
            if direct is not None:
                return direct
            return self._chemical_to_diseases(input_terms, metadata, arguments)
        if input_type == "disease" and report_type == "chems_curated":
            direct = self._curated_diseases_from_ctd(
                "disease", input_terms, metadata, arguments
            )
            if direct is not None:
                return direct
            return self._disease_to_chemicals(input_terms, metadata, arguments)

        return {
            "status": "error",
            "error": f"Unsupported query: input_type={input_type!r}, report_type={report_type!r}.",
            "metadata": metadata,
        }

    def _batch_query(self, input_type: str, report: str, term: str):
        """Rows of one of CTD's own batchQuery reports.

        ``None`` means CTD did not answer with a report (network error, or the
        anti-robot page it serves instead), so a caller can fall back rather
        than read the silence as "no associations". Otherwise a dict with
        ``rows`` and the two markers CTD writes in place of data, which mean
        different things: ``unknown_term`` for "[Object not found]" (CTD does
        not know this name at all) and ``no_data`` for "[No associated data
        found]" (a real gene or chemical with nothing curated in this report).
        """
        try:
            response = requests.get(
                CTD_BATCH_QUERY,
                params={
                    "inputType": input_type,
                    "inputTerms": term,
                    "report": report,
                    "format": "tsv",
                    "action": "Download",
                },
                headers=HEADERS,
                timeout=self.timeout,
            )
            response.raise_for_status()
            text = response.text
        except requests.RequestException:
            return None
        if not isinstance(text, str):
            return None
        lines = [line for line in text.splitlines() if line.strip()]
        # Every report starts with a '# <tab-separated field names>' line.
        if not lines or not lines[0].startswith("#") or "\t" not in lines[0]:
            return None
        header = [name.strip() for name in lines[0].lstrip("#").split("\t")]
        rows = []
        unknown_term = False
        no_data = False
        for line in lines[1:]:
            if _CTD_NOT_FOUND in line:
                unknown_term = True
                continue
            if _CTD_NO_DATA in line:
                no_data = True
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            rows.append(dict(zip(header, parts)))
        return {"rows": rows, "unknown_term": unknown_term, "no_data": no_data}

    @staticmethod
    def _split_ids(value):
        return [part for part in (value or "").split("|") if part]

    @staticmethod
    def _interaction_direction(actions: str):
        """(qualified predicate, direction) for CTD's degree^kind actions."""
        degrees = {action.split("^")[0] for action in actions.split("|") if action}
        directions = {_ACTION_DIRECTION[d] for d in degrees if d in _ACTION_DIRECTION}
        if len(directions) == 1:
            direction = directions.pop()
            return (
                "biolink:causes" if direction else None,
                direction,
            )
        # Both increases and decreases, or only 'affects': no single direction.
        return None, None

    def _filter_organism(self, rows, arguments, metadata):
        """Keep one species' rows, and report what the others were.

        CTD curates human, mouse, rat and more against the same gene symbol, so
        an unfiltered answer mixes species.
        """
        counts: Dict[str, int] = {}
        for row in rows:
            counts[row.get("Organism") or "unspecified"] = (
                counts.get(row.get("Organism") or "unspecified", 0) + 1
            )
        metadata["organism_counts"] = counts
        organism = (arguments.get("organism") or "").strip()
        if not organism:
            return rows
        wanted = _ORGANISM_ALIASES.get(organism.lower(), organism.lower())
        kept = [
            row
            for row in rows
            if wanted in ((row.get("Organism") or "").lower(), row.get("OrganismID"))
        ]
        metadata["organism"] = organism
        if not kept and rows:
            metadata["note"] = (
                f"No interaction is curated in '{organism}'; CTD has "
                f"{len(rows)} in {', '.join(sorted(counts))}. Give the species "
                "as CTD names it ('Homo sapiens') or its NCBI taxonomy ID."
            )
        return kept

    def _chemical_gene_interactions(
        self,
        input_type: str,
        term: str,
        metadata: Dict[str, Any],
        arguments: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Curated chemical-gene interactions, either direction."""
        page_args = _page_arguments(arguments)
        if isinstance(page_args, dict):
            return page_args
        limit, offset = page_args
        answer = self._batch_query(input_type, "cgixns", term)
        if answer is None:
            return {
                "status": "error",
                "error": _GENE_CHEMICAL_UNAVAILABLE,
                "suggestion": _GENE_CHEMICAL_SUGGESTION,
                "metadata": metadata,
            }
        metadata["backend"] = CTD_SOURCE
        rows = answer["rows"]
        if not rows and not answer["unknown_term"]:
            # A real gene or chemical with nothing curated in this direction.
            metadata.update(
                {
                    "total_results": 0,
                    "returned": 0,
                    "result_set_complete": True,
                    "has_more": False,
                    "note": (
                        "CTD knows the "
                        f"{'chemical' if input_type == 'chem' else 'gene'} "
                        f"'{term}' but curates no chemical-gene interaction for it."
                    ),
                }
            )
            return {"status": "success", "data": [], "metadata": metadata}
        if not rows:
            return {
                "status": "error",
                "error": (
                    f"'{term}' is not a "
                    f"{'chemical' if input_type == 'chem' else 'gene'} CTD knows "
                    "(CTD answered '[Object not found]')."
                ),
                "suggestion": (
                    _CHEMICAL_NAME_SUGGESTION
                    if input_type == "chem"
                    else "Use an official gene symbol or an NCBI Gene ID, e.g. 'TP53' or '7157'."
                ),
                "metadata": metadata,
            }
        rows = self._filter_organism(rows, arguments, metadata)
        page = rows[offset : offset + limit]
        edges = []
        for row in page:
            actions = row.get("InteractionActions") or ""
            qualified, direction = self._interaction_direction(actions)
            gene_id = row.get("GeneID") or row.get("GeneId")
            edges.append(
                {
                    "source_id": f"MESH:{row.get('ChemicalID') or row.get('ChemicalId')}",
                    "source_name": row.get("ChemicalName"),
                    "target_id": f"NCBIGene:{gene_id}" if gene_id else None,
                    "target_name": row.get("GeneSymbol"),
                    "predicate": "biolink:affects",
                    "qualified_predicate": qualified,
                    "object_direction_qualifier": direction,
                    "knowledge_level": "knowledge_assertion",
                    "agent_type": "manual_agent",
                    "primary_knowledge_source": "infores:ctd",
                    "interaction": row.get("Interaction"),
                    "interaction_actions": [a for a in actions.split("|") if a],
                    "organism": row.get("Organism") or None,
                    "organism_id": row.get("OrganismID") or None,
                    "cas_registry_number": row.get("CasRN") or None,
                    "pubmed_ids": self._split_ids(
                        row.get("PubMedIDs") or row.get("PubMedIds")
                    ),
                }
            )
        _add_page_metadata(metadata, len(rows), len(edges), limit, offset)
        return {"status": "success", "data": edges, "metadata": metadata}

    def _disease_rows_to_edges(self, rows, subject: str):
        """Gene/chemical <-> disease rows as edges, subject first."""
        edges = []
        for row in rows:
            gene_id = row.get("GeneID") or row.get("GeneId")
            disease = (row.get("DiseaseID"), row.get("DiseaseName"))
            if subject == "gene":
                node = (
                    f"NCBIGene:{gene_id}" if gene_id else None,
                    row.get("GeneSymbol"),
                )
            else:
                chem = row.get("ChemicalID") or row.get("ChemicalId")
                node = (f"MESH:{chem}" if chem else None, row.get("ChemicalName"))
            direct_evidence = row.get("DirectEvidence") or None
            evidences = [e for e in (direct_evidence or "").split("|") if e]
            edges.append(
                {
                    "source_id": node[0],
                    "source_name": node[1],
                    "target_id": disease[0],
                    "target_name": disease[1],
                    "target_name_source": "ctd.DiseaseName",
                    "predicate": None,
                    "qualified_predicate": next(
                        (
                            _EVIDENCE_TO_PREDICATE[e]
                            for e in evidences
                            if e in _EVIDENCE_TO_PREDICATE
                        ),
                        None,
                    ),
                    "object_direction_qualifier": None,
                    "knowledge_level": "knowledge_assertion",
                    "agent_type": "manual_agent",
                    "primary_knowledge_source": "infores:ctd",
                    "direct_evidence": direct_evidence,
                    "disease_categories": self._split_ids(row.get("DiseaseCategories")),
                    "omim_ids": self._split_ids(row.get("OmimIDs")),
                    "pubmed_ids": self._split_ids(
                        row.get("PubMedIDs") or row.get("PubMedIds")
                    ),
                }
            )
        return edges

    def _gene_to_diseases(
        self, term: str, metadata: Dict[str, Any], arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        page_args = _page_arguments(arguments)
        if isinstance(page_args, dict):
            return page_args
        limit, offset = page_args
        answer = self._batch_query("gene", "diseases_curated", term)
        if answer is None:
            return {
                "status": "error",
                "error": _CTD_NO_ANSWER,
                "suggestion": (
                    "Retry, or use gather_gene_disease_associations (DisGeNET, "
                    "OMIM, OpenTargets, GenCC and ClinVar in one call)."
                ),
                "metadata": metadata,
            }
        metadata["backend"] = CTD_SOURCE
        rows = answer["rows"]
        if not rows and not answer["unknown_term"]:
            metadata.update(
                {
                    "total_results": 0,
                    "returned": 0,
                    "result_set_complete": True,
                    "has_more": False,
                    "note": (
                        f"CTD knows the gene '{term}' but curates no disease "
                        "association for it."
                    ),
                }
            )
            return {"status": "success", "data": [], "metadata": metadata}
        if not rows:
            return {
                "status": "error",
                "error": (
                    f"'{term}' is not a gene CTD knows (CTD answered "
                    "'[Object not found]'). Use an official gene symbol or an "
                    "NCBI Gene ID, e.g. 'TP53' or '7157'."
                ),
                "metadata": metadata,
            }
        page = rows[offset : offset + limit]
        edges = self._disease_rows_to_edges(page, "gene")
        _add_page_metadata(metadata, len(rows), len(edges), limit, offset)
        return {"status": "success", "data": edges, "metadata": metadata}

    def _curated_diseases_from_ctd(
        self,
        input_type: str,
        term: str,
        metadata: Dict[str, Any],
        arguments: Dict[str, Any],
    ):
        """CTD's own chemical-disease curation; ``None`` to fall back."""
        page_args = _page_arguments(arguments)
        if isinstance(page_args, dict):
            return page_args
        limit, offset = page_args
        answer = self._batch_query(
            input_type,
            "diseases_curated" if input_type == "chem" else "chems_curated",
            term,
        )
        if answer is None or answer["unknown_term"]:
            # No answer, or a name CTD's own vocabulary refuses: mydisease.info
            # resolves names CTD does not, so let it try.
            return None
        metadata["backend"] = CTD_SOURCE
        rows = answer["rows"]
        if not rows:
            metadata.update(
                {
                    "total_results": 0,
                    "returned": 0,
                    "result_set_complete": True,
                    "has_more": False,
                    "note": (
                        "CTD knows "
                        f"{'the chemical' if input_type == 'chem' else 'the disease'} "
                        f"'{term}' but curates no "
                        f"{'disease' if input_type == 'chem' else 'chemical'} "
                        "association for it."
                    ),
                }
            )
            return {"status": "success", "data": [], "metadata": metadata}
        page = rows[offset : offset + limit]
        subject = "chem" if input_type == "chem" else "chem"
        edges = self._disease_rows_to_edges(page, subject)
        if input_type == "disease":
            # Asked disease -> chemicals: the disease is the subject.
            for edge, row in zip(edges, page):
                edge["source_id"], edge["target_id"] = (
                    edge["target_id"],
                    edge["source_id"],
                )
                edge["source_name"], edge["target_name"] = (
                    edge["target_name"],
                    edge["source_name"],
                )
                edge["target_name_source"] = "ctd.ChemicalName"
        _add_page_metadata(metadata, len(rows), len(edges), limit, offset)
        return {"status": "success", "data": edges, "metadata": metadata}

    def _chemical_to_diseases(
        self, term: str, metadata: Dict[str, Any], arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        page_args = _page_arguments(arguments)
        if isinstance(page_args, dict):
            return page_args
        limit, offset = page_args
        field, value = _chemical_match_field(term)
        metadata["matched_field"] = f"ctd.chemical_related_to_disease.{field}"
        query = f'ctd.chemical_related_to_disease.{field}:"{_escape(value)}"'
        hits = self._search(
            query,
            "mondo.label,umls.mesh.preferred,ctd.chemical_related_to_disease",
            fetch_all=True,
        )
        if hits is None:
            return {
                "status": "error",
                "error": f"'{term}' was not found among CTD's curated chemical-disease associations.",
                "suggestion": _CHEMICAL_NAME_SUGGESTION,
                "metadata": metadata,
            }

        candidates = _collect_chem_disease_candidates(hits, field, value)
        if candidates:
            return self._chem_disease_page(candidates, metadata, limit, offset)

        # The upstream phrase query DID match documents, but no nested entry
        # carries `value` verbatim, so the strict post-filter above threw every
        # fetched row away. Returning `success` with `data: []` here would be a
        # lie the caller cannot distinguish from "CTD curates nothing for this
        # chemical" -- exactly the failure seen for "chromium, hexavalent",
        # which matches 55 documents whose entries are all named
        # "chromium hexavalent ion". Elasticsearch matched the caller's phrase
        # as a sub-phrase of the stored value, so reconstruct which stored
        # values could have produced the match and surface them.
        candidates = _phrase_candidates(hits, field, value)
        if len(candidates) == 1:
            resolved = candidates[0]
            resolved_candidates = _collect_chem_disease_candidates(
                hits, field, resolved
            )
            if resolved_candidates:
                key = (
                    "resolved_chemical_name"
                    if field == "chemical_name"
                    else "resolved_match_value"
                )
                metadata[key] = resolved
                metadata["normalization_note"] = (
                    f"No CTD entry is named exactly '{value}'. All "
                    f"{len(hits)} matching CTD document(s) use the single "
                    f"canonical value '{resolved}' for "
                    f"{metadata['matched_field']}, so that value was used "
                    "instead. Re-run with it for an unambiguous query."
                )
                return self._chem_disease_page(
                    resolved_candidates, metadata, limit, offset
                )

        metadata["total_results"] = 0
        if candidates:
            metadata["candidates"] = candidates
            shown = ", ".join(repr(c) for c in candidates[:10])
            extra = (
                "" if len(candidates) <= 10 else f", and {len(candidates) - 10} more"
            )
            return {
                "status": "error",
                "error": (
                    f"'{term}' is not a canonical CTD value for "
                    f"{metadata['matched_field']}. It matched {len(hits)} CTD "
                    f"document(s), but those records are curated under "
                    f"{len(candidates)} different values: {shown}{extra}. "
                    "Re-run with exactly one of these so the result is "
                    "unambiguous."
                ),
                "suggestion": _CHEMICAL_NAME_SUGGESTION,
                "metadata": metadata,
            }
        return {
            "status": "error",
            "error": (
                f"'{term}' matched {len(hits)} CTD document(s) upstream, but "
                f"none of their curated entries carry '{value}' in {field}, "
                "and no canonical CTD value could be derived from them. The "
                "upstream match was a partial text match rather than a real "
                "chemical identity, so no association can be reported."
            ),
            "suggestion": _CHEMICAL_NAME_SUGGESTION,
            "metadata": metadata,
        }

    def _chem_disease_page(
        self,
        candidates: List[tuple],
        metadata: Dict[str, Any],
        limit: int,
        offset: int,
    ) -> Dict[str, Any]:
        """Format one page of chemical->disease candidates.

        Missing disease labels are resolved only for the rows on this page, so
        paging through a large result does not cost one lookup per row.
        """
        page = candidates[offset : offset + limit]
        edges = []
        unresolved_names = 0
        for entry, disease_id, disease_name, name_source, mesh_fallback in page:
            if not disease_name and disease_id:
                disease_name, name_source = self._resolve_ontology_label(
                    disease_id, mesh_fallback=mesh_fallback
                )
            if not disease_name:
                unresolved_names += 1
            edges.append(
                _format_chem_disease_edge(entry, disease_id, disease_name, name_source)
            )
        _add_page_metadata(metadata, len(candidates), len(edges), limit, offset)
        metadata["unresolved_disease_name_count"] = unresolved_names
        return {"status": "success", "data": edges, "metadata": metadata}

    def _resolve_ontology_label(
        self, disease_id: str, *, mesh_fallback: Optional[str] = None
    ) -> tuple[Optional[str], str]:
        """Resolve a missing disease label through an exact OLS CURIE lookup.

        mydisease.info occasionally indexes a CTD disease document without a
        ``mondo.label`` (confirmed live for EFO:0009426).  Returning a null
        name makes an otherwise valid association look complete while hiding
        its biological meaning.  OLS is consulted only for those exceptional
        records; failure is non-fatal and is exposed as ``unresolved``.
        """
        cached = self._disease_label_cache.get(disease_id)
        if cached is not None:
            return cached
        prefix, separator, local_id = disease_id.partition(":")
        prefix = prefix.lower()

        def resolve_mesh(descriptor: str) -> tuple[Optional[str], str]:
            try:
                response = requests.get(
                    _MESH_LOOKUP,
                    params={"descriptor": descriptor},
                    headers=HEADERS,
                    timeout=self.timeout,
                )
                response.raise_for_status()
                terms = response.json().get("terms") or []
                preferred = next(
                    (term for term in terms if term.get("preferred")), None
                )
                label = (preferred or (terms[0] if terms else {})).get("label")
                return label, "NLM MeSH" if label else "unresolved"
            except (requests.RequestException, ValueError, TypeError, AttributeError):
                return None, "unresolved"

        if not prefix or not separator:
            result = (None, "unresolved")
        elif prefix == "mesh":
            result = resolve_mesh(local_id)
        elif prefix == "umls" and mesh_fallback:
            result = resolve_mesh(mesh_fallback)
        else:
            try:
                response = requests.get(
                    f"{_OLS_BASE}/ontologies/{prefix}/terms",
                    params={"obo_id": disease_id},
                    headers=HEADERS,
                    timeout=self.timeout,
                )
                response.raise_for_status()
                terms = (response.json().get("_embedded") or {}).get("terms") or []
                label = terms[0].get("label") if terms else None
                result = (label, f"EBI OLS ({prefix})" if label else "unresolved")
            except (requests.RequestException, ValueError, TypeError, AttributeError):
                result = (None, "unresolved")
            if not result[0] and mesh_fallback:
                result = resolve_mesh(mesh_fallback)
        self._disease_label_cache[disease_id] = result
        return result

    def _disease_to_chemicals(
        self, term: str, metadata: Dict[str, Any], arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        page_args = _page_arguments(arguments)
        if isinstance(page_args, dict):
            return page_args
        limit, offset = page_args
        mondo_id, disease_label, resolve_note = self._resolve_disease(term)
        if not mondo_id:
            return {
                "status": "error",
                "error": f"'{term}' could not be resolved to a disease known to CTD/MONDO.",
                "metadata": metadata,
            }
        resolved_disease = {"mondo_id": mondo_id, "label": disease_label}
        if resolve_note:
            resolved_disease["note"] = resolve_note["message"]
            resolved_disease["other_candidates"] = resolve_note["candidates"]
        metadata["resolved_disease"] = resolved_disease
        resp = requests.get(
            f"{MYDISEASE_BASE}/disease/{mondo_id}",
            params={"fields": "ctd.chemical_related_to_disease"},
            headers=HEADERS,
            timeout=self.timeout,
        )
        resp.raise_for_status()
        doc = resp.json()
        entries = _ctd_disease_entries(doc)
        total_results = len(entries)
        page = entries[offset : offset + limit]
        edges = [_format_disease_chem_edge(e, mondo_id, disease_label) for e in page]
        _add_page_metadata(metadata, total_results, len(edges), limit, offset)
        return {"status": "success", "data": edges, "metadata": metadata}

    @staticmethod
    def _mondo_label(hit: Dict[str, Any]) -> Optional[str]:
        """Extract a MONDO label from a document whose ``mondo`` block may be a
        dict or (for biothings-merged documents) a list of dicts."""
        mondo = hit.get("mondo")
        if isinstance(mondo, list):
            mondo = mondo[0] if mondo else {}
        return (mondo or {}).get("label")

    def _resolve_disease(self, term: str) -> tuple:
        """Resolve a disease name, MONDO CURIE, or MeSH ID.

        Returns ``(mondo_id, label, note)``. ``note`` is ``None`` for an
        unambiguous resolution (a CURIE, a MeSH xref, or a free-text term that
        matches a MONDO label exactly, case-insensitively). It is a dict with a
        ``message`` and the ranked ``candidates`` only when a free-text term has
        NO exact MONDO label and was therefore resolved to a *different*, more
        specific disease, so the caller can disclose which record was actually
        used instead of silently chaining it downstream.
        """
        prefix, value = _term_and_prefix(term)
        if _MONDO_RE.match(term):
            mondo_id = term.upper()
        elif prefix == "MESH" or _MESH_ID_RE.match(term):
            mesh_id = value if prefix else term
            hits = self._search(f'mondo.xrefs.mesh:"{_escape(mesh_id)}"', "mondo.label")
            if not hits:
                return None, None, None
            return hits[0].get("_id"), self._mondo_label(hits[0]), None
        else:
            # Plain free-text search over the whole mydisease.info index also
            # matches DOID/OMIM/etc. documents that carry no `mondo` block at
            # all (confirmed live for "asthma" -- the top two hits were DOID
            # documents with no ctd data). Restricting the match to the
            # `mondo.label` field keeps results anchored to MONDO documents,
            # which is what `/v1/disease/<id>` and the ctd cross-reference
            # both expect.
            #
            # `mondo.label:"X"` is an Elasticsearch phrase query, NOT an exact
            # match: it also ranks labels that merely CONTAIN the phrase, so
            # with size=1 a general term silently resolved to a more specific
            # disease (confirmed live: "diabetes" -> MONDO:0015967 "monogenic
            # diabetes"; "cell lung" -> "squamous cell lung carcinoma"). Fetch
            # several, prefer an exact (case-insensitive) label match when one
            # exists, and when none does, disclose the chosen record and the
            # other candidates rather than chaining a differently-named
            # disease's id into the downstream CTD lookup unannounced.
            hits = self._search(
                f'mondo.label:"{_escape(term)}"', "mondo.label", size=25
            )
            if not hits:
                return None, None, None
            term_norm = term.strip().lower()
            exact = next(
                (
                    h
                    for h in hits
                    if (self._mondo_label(h) or "").strip().lower() == term_norm
                ),
                None,
            )
            if exact is not None:
                return exact.get("_id"), self._mondo_label(exact), None
            candidates: List[Dict[str, Any]] = []
            seen: set = set()
            for h in hits:
                cid = h.get("_id")
                if cid and cid not in seen:
                    seen.add(cid)
                    candidates.append({"mondo_id": cid, "label": self._mondo_label(h)})
            top = hits[0]
            note = {
                "message": (
                    f"No MONDO disease is labelled exactly '{term}'. The search "
                    f"matched '{term}' as a sub-phrase of {len(candidates)} more "
                    "specific MONDO label(s); the top-ranked record "
                    f"('{self._mondo_label(top)}', {top.get('_id')}) was used. "
                    "Re-run with an exact MONDO label or CURIE to select a "
                    "different disease."
                ),
                "candidates": candidates[:10],
            }
            return top.get("_id"), self._mondo_label(top), note

        resp = requests.get(
            f"{MYDISEASE_BASE}/disease/{mondo_id}",
            params={"fields": "mondo.label"},
            headers=HEADERS,
            timeout=self.timeout,
        )
        if resp.status_code == 404:
            return None, None, None
        resp.raise_for_status()
        doc = resp.json()
        return mondo_id, self._mondo_label(doc), None

    def _search(
        self,
        query: str,
        fields: str,
        size: int = 200,
        *,
        fetch_all: bool = False,
    ) -> Optional[List[Dict[str, Any]]]:
        hits: List[Dict[str, Any]] = []
        page_offset = 0
        while True:
            resp = requests.get(
                f"{MYDISEASE_BASE}/query",
                params={
                    "q": query,
                    "fields": fields,
                    "size": size,
                    "from": page_offset,
                },
                headers=HEADERS,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            page_hits = data.get("hits") or []
            hits.extend(page_hits)
            total = int(data.get("total", len(hits)))
            page_offset += len(page_hits)
            if not fetch_all or not page_hits or page_offset >= total:
                break
        return hits or None


def _escape(value: str) -> str:
    return value.replace('"', "").replace("\\", "")


def _page_arguments(arguments: Dict[str, Any]) -> tuple[int, int] | Dict[str, Any]:
    limit = arguments.get("limit", 100)
    offset = arguments.get("offset", 0)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        return {
            "status": "error",
            "error": "limit must be an integer between 1 and 1000",
        }
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        return {
            "status": "error",
            "error": "offset must be a non-negative integer",
        }
    return limit, offset


def _add_page_metadata(
    metadata: Dict[str, Any],
    total_results: int,
    returned: int,
    limit: int,
    offset: int,
) -> None:
    has_more = offset + returned < total_results
    metadata.update(
        {
            "total_results": total_results,
            "returned": returned,
            "limit": limit,
            "offset": offset,
            "has_more": has_more,
            "next_offset": offset + returned if has_more else None,
            "result_set_complete": offset == 0 and not has_more,
        }
    )


def _ctd_disease_entries(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flatten a mydisease.info document's chemical_related_to_disease entries.

    BioThings occasionally merges more than one source record onto the same
    disease document, in which case `ctd` itself is a list of sub-documents
    instead of a single dict -- confirmed live for MONDO:0002525. Handle both
    shapes and always return a flat list of entry dicts.
    """
    ctd_field = doc.get("ctd") or []
    ctd_docs = ctd_field if isinstance(ctd_field, list) else [ctd_field]
    entries: List[Dict[str, Any]] = []
    for ctd_doc in ctd_docs:
        if not isinstance(ctd_doc, dict):
            continue
        related = ctd_doc.get("chemical_related_to_disease") or []
        entries.extend(related if isinstance(related, list) else [related])
    return entries


def _pubmed_ids(entry: Dict[str, Any]) -> Any:
    """CTD entries usually carry one PMID but sometimes a list of several."""
    pubmed = entry.get("pubmed")
    if isinstance(pubmed, list):
        return pubmed
    return [pubmed] if pubmed else []


def _entry_values(entry: Dict[str, Any], field: str) -> List[str]:
    """Every non-empty string value an entry carries for `field`.

    BioThings sometimes collapses repeated sub-fields into a list, so a single
    entry's `chemical_name` may be either a scalar or a list of scalars.
    """
    raw = entry.get(field)
    if raw is None:
        return []
    values = raw if isinstance(raw, list) else [raw]
    return [str(v).strip() for v in values if v is not None and str(v).strip()]


def _entry_matches(entry: Dict[str, Any], field: str, value: str) -> bool:
    """Strict, case-insensitive full-string match -- the preferred match.

    Deliberately NOT a substring match: `"chromium"` must keep meaning the CTD
    chemical named `Chromium` and must never silently widen to
    `"chromium hexavalent ion"`. Callers that find zero strict matches against
    a non-empty hit set go through `_phrase_candidates` instead, which
    discloses the widening.
    """
    wanted = value.strip().lower()
    return any(v.lower() == wanted for v in _entry_values(entry, field))


_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokens(value: str) -> List[str]:
    return _TOKEN_RE.findall(str(value).lower())


def _is_subphrase(needle: List[str], haystack: List[str]) -> bool:
    """True if `needle` occurs as a contiguous run of tokens within `haystack`."""
    if not needle or len(needle) > len(haystack):
        return False
    return any(
        haystack[i : i + len(needle)] == needle
        for i in range(len(haystack) - len(needle) + 1)
    )


def _phrase_candidates(hits: List[Dict[str, Any]], field: str, value: str) -> List[str]:
    """Distinct stored values that could have produced the upstream match.

    mydisease.info runs the tool's `field:"<value>"` query as an Elasticsearch
    phrase query over an analysed text field, so it matches whenever the
    caller's tokens appear as a contiguous run inside the stored value --
    `"chromium, hexavalent"` matches the stored `"chromium hexavalent ion"`.
    Reconstructing that same sub-phrase rule locally tells us which stored
    values the caller actually reached, without inventing a synonym table and
    without loosening the strict match in `_entry_matches`. Order of first
    appearance is preserved and comparison is case-insensitive.
    """
    needle = _tokens(value)
    found: Dict[str, str] = {}
    for hit in hits:
        for entry in _ctd_disease_entries(hit):
            for text in _entry_values(entry, field):
                key = text.lower()
                if key in found:
                    continue
                if _is_subphrase(needle, _tokens(text)):
                    found[key] = text
    return list(found.values())


def _collect_chem_disease_candidates(
    hits: List[Dict[str, Any]], field: str, value: str
) -> List[tuple]:
    """Every nested CTD entry across `hits` that strictly matches `value`.

    Returned as unformatted ``(entry, disease_id, disease_name, name_source,
    mesh_fallback)`` tuples so the caller can page before resolving labels.
    """
    candidates: List[tuple] = []
    for hit in hits:
        disease_id = hit.get("_id")
        disease_name = _first_nested_value(hit, "mondo", "label")
        name_source = "mydisease.mondo.label" if disease_name else "unresolved"
        mesh_fallback = _first_nested_value(hit, "umls", "mesh", "preferred")
        for entry in _ctd_disease_entries(hit):
            if not _entry_matches(entry, field, value):
                continue
            candidates.append(
                (entry, disease_id, disease_name, name_source, mesh_fallback)
            )
    return candidates


_EVIDENCE_TO_PREDICATE = {
    "marker/mechanism": "biolink:contributes_to",
    "therapeutic": "biolink:treats",
}


def _format_chem_disease_edge(
    entry: Dict[str, Any],
    disease_id: Optional[str],
    disease_name: Optional[str],
    disease_name_source: str = "mydisease.mondo.label",
) -> Dict[str, Any]:
    mesh_chem = entry.get("mesh_chemical_id")
    cas = entry.get("cas_registry_number")
    source_id = f"MESH:{mesh_chem}" if mesh_chem else (f"CAS:{cas}" if cas else None)
    direct_evidence = entry.get("direct_evidence")
    return {
        "source_id": source_id,
        "source_name": entry.get("chemical_name"),
        "target_id": disease_id,
        "target_name": disease_name,
        "target_name_source": disease_name_source,
        "predicate": None,
        "qualified_predicate": _EVIDENCE_TO_PREDICATE.get(direct_evidence),
        "object_direction_qualifier": None,
        "knowledge_level": "knowledge_assertion",
        "agent_type": "manual_agent",
        "primary_knowledge_source": "infores:ctd",
        "direct_evidence": direct_evidence,
        "pubmed_ids": _pubmed_ids(entry),
    }


def _format_disease_chem_edge(
    entry: Dict[str, Any], disease_id: str, disease_name: Optional[str]
) -> Dict[str, Any]:
    mesh_chem = entry.get("mesh_chemical_id")
    cas = entry.get("cas_registry_number")
    target_id = f"MESH:{mesh_chem}" if mesh_chem else (f"CAS:{cas}" if cas else None)
    direct_evidence = entry.get("direct_evidence")
    return {
        "source_id": disease_id,
        "source_name": disease_name,
        "target_id": target_id,
        "target_name": entry.get("chemical_name"),
        "predicate": None,
        "qualified_predicate": _EVIDENCE_TO_PREDICATE.get(direct_evidence),
        "object_direction_qualifier": None,
        "knowledge_level": "knowledge_assertion",
        "agent_type": "manual_agent",
        "primary_knowledge_source": "infores:ctd",
        "direct_evidence": direct_evidence,
        "pubmed_ids": _pubmed_ids(entry),
    }
