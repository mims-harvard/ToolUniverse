import os
import re
import requests
from typing import Any, Dict, List, Tuple
from difflib import SequenceMatcher

from .base_tool import BaseTool
from .tool_registry import register_tool


# Every field tag the Cellosaurus API accepts in its `fields` parameter, as
# https://api.cellosaurus.org/api-fields publishes them. That page gives the
# canonical name in its "Field tag" column and an abbreviation in a second
# "Short name" column; 25 fields have both ("genome-ancestry"/"anc",
# "characteristics"/"char", "sequence-variation"/"var" and so on). This set
# held only the abbreviations, so a caller who followed the link in the
# tool's own parameter description and used the page's primary column was
# refused -- verified live 2026-12-29: the service accepts all 25 long names
# and returns the same content as the short form. These are query tags, not
# JSON response keys.
# Solr boolean operators. They are query syntax, never a value to map to a
# Cellosaurus field.
_BOOLEANS = {"and", "or", "not"}

# Words that name the thing every record in a cell-line registry already is.
# They carry no selectivity, and mapping one into a field made a conjunct that
# matches nothing: measured live on 2026-12-29, `cell:cells` -> 0 of 169,026
# cell lines, so it zeroed every query the word "cells" appeared in.
_GENERIC_NOUNS = {"cell", "cells", "cellline", "celllines", "line", "lines"}

# Function words. ``_convert_query`` already strips these before building its
# fallback query, but the term extraction ran on the raw text, so "cell lines
# from breast tissue" emitted ``from:from`` -- the word "from" matched the
# field tag of the same name and became its own value.
_STOPWORDS = {
    "with",
    "from",
    "in",
    "of",
    "for",
    "the",
    "a",
    "an",
    "to",
    "by",
    "on",
    "at",
    "that",
    "any",
    "all",
}


def _is_evidence_of_a_field(reason: str) -> bool:
    """Whether a term-to-field match is semantic rather than a spelling fluke.

    ``_map_term_to_field`` scored a term against each field's own *name* and
    *description* with ``SequenceMatcher`` and treated the ratio as confidence.
    Spelling a little like a field's name is not evidence that a word is a
    value for that field: "crispr" scored 0.44 against "registration" and so
    became ``reg:crispr``, "tissue" 0.47 against "misspelling", "lung" 0.40
    against "misspelling" -- every one of those is pure character overlap. The
    keyword lists and the species table are the parts that carry meaning, and
    on the queries measured they produced a 1.0 match whenever a term really
    did belong to a field.
    """
    return reason in ("direct_field_tag", "species_mapping") or reason.startswith(
        "keyword_match:"
    )


_ACCESSION_RE = re.compile(r"^CVCL_[A-Z0-9]{4}$")

# The field tags that bring `reference-list` into the reply.
_REFERENCE_FIELDS = {"ref", "rx", "ra", "rt", "rl"}

CELLOSAURUS_FIELDS = {
    "ac",
    "acas",
    "ag",
    "anc",
    "anec",
    "anecdotal",
    "biot",
    "biotechnology",
    "breed",
    "ca",
    "caution",
    "cc",
    "cell",
    "cell-type",
    "ch",
    "char",
    "characteristics",
    "derived-from-site",
    "di",
    "din",
    "dio",
    "disc",
    "discontinued",
    "donor",
    "donor-info",
    "doubling-time",
    "dr",
    "dt",
    "dtc",
    "dtu",
    "dtv",
    "from",
    "genome-ancestry",
    "group",
    "hi",
    "hla",
    "id",
    "idsy",
    "int",
    "integrated",
    "kar",
    "karyotype",
    "knockout",
    "ko",
    "mab-isotype",
    "mab-target",
    "mabi",
    "mabt",
    "misc",
    "miscellaneous",
    "miss",
    "misspelling",
    "msi",
    "oi",
    "omics",
    "ox",
    "part",
    "part-of",
    "pop",
    "population",
    "prob",
    "problematic",
    "ra",
    "ref",
    "reg",
    "registration",
    "res",
    "resistance",
    "rl",
    "rt",
    "rx",
    "sen",
    "senescence",
    "sequence-variation",
    "site",
    "str",
    "sx",
    "sy",
    "tfor",
    "time",
    "transformant",
    "var",
    "vir",
    "virology",
    "ww",
}


# Publications resolved onto one cell line. HeLa (CVCL_0030) cites 83, and
# each `reference-list` entry is an internal pointer -- {"resource-internal-ref":
# "CelloPub=CLPUB00047"} -- into the response's own top-level
# `publication-list`, which the wrapper did not return. So the references
# reached the caller as opaque ids with no title, journal or PubMed id.
PUBLICATIONS_PER_CELL_LINE = 100
AUTHORS_PER_PUBLICATION = 12


def _publication_record(publication: dict) -> dict:
    """One Cellosaurus publication, with the identifiers it is cited by."""
    xrefs = []
    for xref in publication.get("xref-list") or []:
        if not isinstance(xref, dict):
            continue
        xrefs.append(
            {
                "database": xref.get("database"),
                "accession": xref.get("accession"),
                "category": xref.get("category"),
                "url": xref.get("url"),
            }
        )
    authors = []
    for author in publication.get("author-list") or []:
        if not isinstance(author, dict):
            continue
        name = author.get("name") or " ".join(
            part for part in (author.get("last-name"), author.get("first-name")) if part
        )
        if name:
            authors.append(name.strip())
        if len(authors) >= AUTHORS_PER_PUBLICATION:
            break
    return {
        "internal_id": publication.get("internal-id"),
        "type": publication.get("type"),
        "title": publication.get("title"),
        "journal_name": publication.get("journal-name"),
        "date": publication.get("date"),
        "volume": publication.get("volume"),
        "first_page": publication.get("first-page"),
        "last_page": publication.get("last-page"),
        "authors": authors,
        "author_count": len(publication.get("author-list") or []),
        # Where the PubMed id and DOI live.
        "cross_references": xrefs,
    }


def _cell_line_publications(cellosaurus_data: dict, cell_line: dict) -> list:
    """The cell line's own references, resolved against the publication list.

    A reference whose publication the response does not inline is reported
    as its bare internal ref rather than dropped, so a caller can see that a
    citation exists and could not be resolved.
    """
    by_id = {}
    for publication in cellosaurus_data.get("publication-list") or []:
        if isinstance(publication, dict) and publication.get("internal-id"):
            by_id[str(publication["internal-id"])] = publication
    out = []
    for reference in cell_line.get("reference-list") or []:
        if not isinstance(reference, dict):
            continue
        ref = reference.get("resource-internal-ref")
        if not ref:
            continue
        key = str(ref).split("=", 1)[-1]
        publication = by_id.get(key) or by_id.get(str(ref))
        if publication:
            out.append(_publication_record(publication))
        else:
            out.append({"internal_id": key, "title": None, "cross_references": []})
        if len(out) >= PUBLICATIONS_PER_CELL_LINE:
            break
    return out


@register_tool("CellosaurusSearchTool")
class CellosaurusSearchTool(BaseTool):
    """
    Tool to search Cellosaurus cell lines using the official API.
    """

    def __init__(self, tool_config, base_url="https://api.cellosaurus.org"):
        super().__init__(tool_config)
        self.base_url = base_url
        self.timeout_seconds = int(os.environ.get("CELLOSAURUS_TIMEOUT", "30"))

    def run(self, arguments):
        q = arguments.get("q")
        offset = arguments.get("offset", 0)
        size = arguments.get("size", 20)

        if q is None or not str(q).strip():
            return {"status": "error", "error": "`q` parameter is required."}

        fields = arguments.get("fields")
        if isinstance(fields, str):
            fields = [part.strip() for part in fields.split(",") if part.strip()]
        if fields:
            invalid = [f for f in fields if f not in CELLOSAURUS_FIELDS]
            if invalid:
                return {
                    "status": "error",
                    "error": (
                        f"Invalid fields: {invalid}. Valid abbreviations: "
                        f"{sorted(CELLOSAURUS_FIELDS)}"
                    ),
                }

        return self._search_cell_lines(str(q).strip(), offset, size, fields)

    def _count_matches(self, query):
        """Total number of cell lines matching ``query`` (Solr ``numFound``).

        The JSON response carries only the requested page and no hit count, so
        a caller could not tell a 20-row page of a 2,872-hit query (HeLa) from
        a query that truly has 20 matches. ``numFound`` is reported only in the
        txt format's header, so a cheap rows=0 request is made for it. Returns
        None (not a wrong number) if the count could not be obtained.
        """
        try:
            resp = requests.get(
                f"{self.base_url}/search/cell-line",
                params={
                    "q": query.strip(),
                    "start": 0,
                    "rows": 0,
                    "format": "txt",
                    "fields": "ac",
                },
                headers={"Accept": "text/plain"},
                timeout=self.timeout_seconds,
            )
            resp.raise_for_status()
            match = re.search(r"response\.numFound:\s*(\d+)", resp.text)
            return int(match.group(1)) if match else None
        except Exception:
            return None

    def _search_cell_lines(self, query, offset, size, fields=None):
        """
        Search Cellosaurus cell lines using the /search/cell-line endpoint.
        """
        try:
            # Cellosaurus search is Solr-backed: page size is ``rows`` and
            # the cursor is ``start``. The tool's public ``size`` / ``offset``
            # names are preserved; ``size`` and ``offset`` are ignored by the API.
            params = {"q": query.strip(), "start": offset, "rows": size}
            # A full record runs to hundreds of kilobytes -- one HeLa hit is
            # ~670 KB -- so trimming is what makes the result usable at all.
            if fields:
                params["fields"] = ",".join(fields)

            url = f"{self.base_url}/search/cell-line"
            headers = {"Accept": "application/json"}
            resp = requests.get(
                url,
                params=params,
                headers=headers,
                timeout=self.timeout_seconds,
            )
            resp.raise_for_status()
            data = resp.json()

            # Extract cell lines from the API response structure
            cell_lines = []

            if isinstance(data, dict) and "Cellosaurus" in data:
                cellosaurus_data = data["Cellosaurus"]
                if "cell-line-list" in cellosaurus_data:
                    cell_lines = cellosaurus_data["cell-line-list"]
                    # The response has TWO top-level keys and this returned
                    # one of them. Each cell line keeps its `reference-list`,
                    # whose entries are bare pointers like
                    # {"resource-internal-ref": "CelloPub=CLPUB00047"} -- and
                    # the table they point into is the `publication-list` that
                    # was being discarded. For HeLa that is 83 references, all
                    # 83 resolvable, handed back as 83 opaque strings, many of
                    # them Cellosaurus-internal ids that resolve to nothing
                    # public. Nothing was missing from the row; the row could
                    # not be used. The detail tool already had the resolver.
                    for cell_line in cell_lines:
                        if isinstance(cell_line, dict):
                            cell_line["publications"] = _cell_line_publications(
                                cellosaurus_data, cell_line
                            )

            returned = len(cell_lines)
            # ``total`` used to be len(cell_lines) -- the page size -- so a
            # HeLa search returned "total": 20 while 2,872 cell lines match.
            total_matches = self._count_matches(query)
            if total_matches is not None:
                has_more = offset + returned < total_matches
            else:
                has_more = returned == size
            return {
                "success": True,
                "results": {
                    "cell_lines": cell_lines,
                    # True Solr numFound across all pages, or null if the count
                    # request failed. NOT the page size.
                    "total": total_matches,
                    "returned": returned,
                    "offset": offset,
                    "size": size,
                    "has_more": has_more,
                    "next_offset": (offset + returned) if has_more else None,
                },
                "query": query.strip(),
            }
        except requests.HTTPError as http_err:
            status = getattr(http_err.response, "status_code", None)
            return {"status": "error", "error": f"HTTP {status}: {http_err}"}
        except Exception as e:
            return {"status": "error", "error": str(e)}


@register_tool("CellosaurusQueryConverterTool")
class CellosaurusQueryConverterTool(BaseTool):
    """
    Tool to convert natural language queries to Solr syntax for
    Cellosaurus API.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)

        # Complete Cellosaurus field definitions from official API
        # documentation
        # https://api.cellosaurus.org/api-fields
        self.cellosaurus_fields = {
            "id": {
                "short_name": "-",
                "description": (
                    "Recommended name. Most frequently the name of the cell "
                    "line as provided in the original publication."
                ),
                "keywords": [
                    "name",
                    "cell line",
                    "cellline",
                    "recommended",
                    "publication",
                ],
            },
            "sy": {
                "short_name": "-",
                "description": (
                    "List of synonyms. We try to list all the different "
                    "synonyms for the cell line, including alternative use of "
                    "lower and upper cases characters. Misspellings are not "
                    'included in synonyms (see the "misspelling" tag).'
                ),
                "keywords": [
                    "synonym",
                    "synonyms",
                    "alias",
                    "alternative",
                    "different names",
                ],
            },
            "idsy": {
                "short_name": "-",
                "description": (
                    "Recommended name with all its synonyms. Concatenation of "
                    "ID and SY."
                ),
                "keywords": [
                    "name",
                    "synonyms",
                    "combined",
                    "concatenation",
                ],
            },
            "ac": {
                "short_name": "-",
                "description": (
                    "Primary accession. It is the unique identifier of the "
                    "cell line. It is normally stable across Cellosaurus "
                    "versions but when two entries are merged, one of the two "
                    "accessions stays primary while the second one becomes "
                    "secondary (see ACAS)"
                ),
                "keywords": [
                    "accession",
                    "primary",
                    "identifier",
                    "unique",
                    "stable",
                ],
            },
            "acas": {
                "short_name": "-",
                "description": (
                    "Primary and secondary accession. Secondary accession are "
                    "former primary accession kept here to ensure the access "
                    "to a cell line via old identifiers."
                ),
                "keywords": [
                    "accession",
                    "primary",
                    "secondary",
                    "former",
                    "old identifiers",
                ],
            },
            "dr": {
                "short_name": "-",
                "description": (
                    "Cross-references to external resources: cell catalogs, "
                    "databases, resources listing cell lines as samples or to "
                    "ontologies. A cross-reference has two parts: the short "
                    "name of the resource (i.e. CCLE) and an identifier used "
                    "to locate a particular entry of the resource related to "
                    "the cell line. For a formal description of all the "
                    "resources referred to in Cellosaurus, see here ."
                ),
                "keywords": [
                    "cross-reference",
                    "external",
                    "catalog",
                    "database",
                    "atcc",
                    "dsmz",
                    "ccle",
                    "ecacc",
                ],
            },
            "ref": {
                "short_name": "-",
                "description": (
                    "Publication references. Mostly publications describing "
                    "the establishment of a cell line or its "
                    "characterization. Can be journal articles, book "
                    "chapters, patents and theses. Contains the "
                    "cross-reference of the publication, its title, authors "
                    "(or group/consortium) and citation elements."
                ),
                "keywords": [
                    "reference",
                    "publication",
                    "paper",
                    "article",
                    "journal",
                    "book",
                    "patent",
                    "thesis",
                ],
            },
            "rx": {
                "short_name": "-",
                "description": (
                    "Publication cross-reference. A unique identifier "
                    "allowing access the publication online. The "
                    "cross-reference has two parts: the shortname of the "
                    "online resource (i.e. PubMed, DOI, PMCID, CLPUB) "
                    "and an identifier used to locate the particular "
                    "publication related to the cell line. For a formal "
                    "description of all the resources referred to in "
                    "Cellosaurus, see here ."
                ),
                "keywords": [
                    "cross-reference",
                    "online",
                    "pubmed",
                    "doi",
                    "pmcid",
                    "clpub",
                    "patent",
                    "identifier",
                ],
            },
            "ra": {
                "short_name": "-",
                "description": (
                    "Publication authors. List of authors of a publication "
                    "referenced in a cell line entry."
                ),
                "keywords": [
                    "author",
                    "authors",
                    "written by",
                    "publication",
                ],
            },
            "rt": {
                "short_name": "-",
                "description": (
                    "Publication title. Title of a publication referenced in "
                    "cell line entry."
                ),
                "keywords": ["title", "paper", "article", "publication"],
            },
            "rl": {
                "short_name": "-",
                "description": (
                    "Publication citation elements. Citation elements of a "
                    "publication referenced in a cell line entry."
                ),
                "keywords": ["citation", "cite", "reference", "elements"],
            },
            "ww": {
                "short_name": "-",
                "description": "Web page related to the cell line",
                "keywords": ["website", "web page", "homepage", "url"],
            },
            "anc": {
                "short_name": "genome-ancestry",
                "description": (
                    "Estimated ethnic ancestry of the donor of a human cell "
                    "line based on the analysis of its genome."
                ),
                "keywords": [
                    "ancestry",
                    "ethnic",
                    "genetic background",
                    "genome",
                    "donor",
                ],
            },
            "hla": {
                "short_name": "-",
                "description": (
                    "HLA typing information. Alleles identified on the MHC "
                    "type I and type II genes of the donor of a human cell "
                    "line."
                ),
                "keywords": [
                    "hla",
                    "mhc",
                    "typing",
                    "alleles",
                    "genes",
                    "donor",
                ],
            },
            "reg": {
                "short_name": "registration",
                "description": (
                    "Official list, or register in which the cell line is registered."
                ),
                "keywords": [
                    "registration",
                    "registered",
                    "official",
                    "register",
                ],
            },
            "var": {
                "short_name": "sequence-variation",
                "description": (
                    "Important sequence variations of the cell line compared "
                    "to the reference genome of the species."
                ),
                "keywords": [
                    "variation",
                    "mutation",
                    "sequence",
                    "variant",
                    "snv",
                    "indel",
                ],
            },
            "anec": {
                "short_name": "anecdotal",
                "description": (
                    "Anecdotal details regarding the cell line (its origin, "
                    "its name or any other particularity)."
                ),
                "keywords": [
                    "anecdotal",
                    "story",
                    "history",
                    "background",
                    "origin",
                ],
            },
            "biot": {
                "short_name": "biotechnology",
                "description": (
                    "Type of use of the cell line in a biotechnological context."
                ),
                "keywords": [
                    "biotechnology",
                    "biotech",
                    "production",
                    "manufacturing",
                    "use",
                ],
            },
            "breed": {
                "short_name": "-",
                "description": (
                    "Breed or subspecies an animal cell line is derived from "
                    "with breed identifiers from FlyBase_Strain, RS and VBO."
                ),
                "keywords": [
                    "breed",
                    "subspecies",
                    "animal",
                    "flybase",
                    "strain",
                ],
            },
            "caution": {
                "short_name": "-",
                "description": (
                    "Errors, inconsistencies, ambiguities regarding the "
                    "origin or other aspects of the cell line."
                ),
                "keywords": [
                    "caution",
                    "warning",
                    "error",
                    "inconsistency",
                    "ambiguity",
                ],
            },
            "cell": {
                "short_name": "cell-type",
                "description": ("Cell type from which the cell line is derived."),
                "keywords": ["cell type", "cell", "derived", "type"],
            },
            "char": {
                "short_name": "characteristics",
                "description": (
                    "Production process or specific biological properties of "
                    "the cell line."
                ),
                "keywords": [
                    "characteristics",
                    "properties",
                    "biological",
                    "production",
                    "process",
                    "cancer",
                    "tumor",
                    "malignant",
                ],
            },
            "donor": {
                "short_name": "donor-info",
                "description": (
                    "Miscellaneous information relevant to the donor of the cell line."
                ),
                "keywords": [
                    "donor",
                    "patient",
                    "miscellaneous",
                    "information",
                ],
            },
            "site": {
                "short_name": "derived-from-site",
                "description": (
                    "Body part (tissue or organ) the cell line is derived from."
                ),
                "keywords": [
                    "site",
                    "tissue",
                    "organ",
                    "body part",
                    "derived",
                    "lung",
                    "breast",
                    "colon",
                    "skin",
                    "blood",
                    "bone",
                    "brain",
                ],
            },
            "disc": {
                "short_name": "discontinued",
                "description": (
                    "Discontinuation status of the cell line in a cell line catalog."
                ),
                "keywords": [
                    "discontinued",
                    "unavailable",
                    "no longer available",
                    "status",
                ],
            },
            "time": {
                "short_name": "doubling-time",
                "description": "Population doubling-time of the cell line.",
                "keywords": [
                    "doubling time",
                    "doubling",
                    "population",
                    "time",
                    "hours",
                ],
            },
            "from": {
                "short_name": "-",
                "description": (
                    "Laboratory, research institute, university having "
                    "established the cell line."
                ),
                "keywords": [
                    "laboratory",
                    "lab",
                    "institute",
                    "university",
                    "established",
                ],
            },
            "group": {
                "short_name": "-",
                "description": (
                    "Specific group the cell line belongs to (example: fish "
                    "cell lines, vaccine production cell lines)."
                ),
                "keywords": [
                    "group",
                    "fish cell lines",
                    "vaccine production",
                    "stem cell",
                    "embryonic",
                ],
            },
            "kar": {
                "short_name": "karyotype",
                "description": (
                    "Information relevant to the chromosomes of a cell line "
                    "(often to describe chromosomal abnormalities)."
                ),
                "keywords": [
                    "karyotype",
                    "chromosome",
                    "chromosomal",
                    "abnormalities",
                    "defects",
                ],
            },
            "ko": {
                "short_name": "knockout",
                "description": (
                    "Gene(s) knocked-out in the cell line and method to obtain the KO."
                ),
                "keywords": ["knockout", "ko", "gene", "knocked-out"],
            },
            "msi": {
                "short_name": "-",
                "description": "Microsatellite instability degree.",
                "keywords": ["msi", "microsatellite instability"],
            },
            "misc": {
                "short_name": "miscellaneous",
                "description": "Miscellaneous remarks about the cell line.",
                "keywords": [
                    "miscellaneous",
                    "other",
                    "additional",
                    "notes",
                    "remarks",
                ],
            },
            "miss": {
                "short_name": "misspelling",
                "description": (
                    "Identified misspelling(s) of the cell line name with in "
                    "some case the specific publication or external resource "
                    "entry where it appears."
                ),
                "keywords": ["misspelling", "misspelled", "typo"],
            },
            "mabi": {
                "short_name": "mab-isotype",
                "description": (
                    "Monoclonal antibody isotype. Examples: IgG2a, kappa; IgM, lambda."
                ),
                "keywords": [
                    "isotype",
                    "igg",
                    "igm",
                    "iga",
                    "ige",
                    "monoclonal antibody",
                ],
            },
            "mabt": {
                "short_name": "mab-target",
                "description": (
                    "Monoclonal antibody target molecule. Generally a "
                    "specific protein or chemical compound."
                ),
                "keywords": [
                    "antibody",
                    "mab",
                    "target",
                    "targeting",
                    "protein",
                    "molecule",
                ],
            },
            "omics": {
                "short_name": "-",
                "description": ('"Omics" study(ies) carried out on the cell line.'),
                "keywords": [
                    "omics",
                    "genomics",
                    "transcriptomics",
                    "proteomics",
                    "metabolomics",
                    "study",
                ],
            },
            "part": {
                "short_name": "part-of",
                "description": (
                    "The cell line belongs to a specific panel or collection "
                    "of cell lines."
                ),
                "keywords": ["part", "panel", "collection", "belongs to"],
            },
            "pop": {
                "short_name": "population",
                "description": (
                    "Ethnic group, nationality of the individual from which "
                    "the cell line was sampled."
                ),
                "keywords": [
                    "population",
                    "ethnic",
                    "nationality",
                    "caucasian",
                    "african",
                    "asian",
                ],
            },
            "prob": {
                "short_name": "problematic",
                "description": (
                    "Known problem(s) related to the cell line: contaminated, "
                    "misidentified, misclassified cell line or appearing in a "
                    "retracted paper."
                ),
                "keywords": [
                    "problematic",
                    "contaminated",
                    "misidentified",
                    "problem",
                    "retracted",
                ],
            },
            "res": {
                "short_name": "resistance",
                "description": (
                    "Selected to be resistant to some chemical compound "
                    "(like a drug used in chemotherapy) or toxin. with a "
                    "cross-reference to either ChEBI, DrugBank, NCIt or "
                    "UniProtKB."
                ),
                "keywords": [
                    "resistance",
                    "resistant",
                    "drug",
                    "chemotherapy",
                    "toxin",
                    "cisplatin",
                    "doxorubicin",
                ],
            },
            "sen": {
                "short_name": "senescence",
                "description": "When a finite cell line will senesce.",
                "keywords": ["senescence", "senescent", "finite"],
            },
            "int": {
                "short_name": "integrated",
                "description": (
                    "Genetic element(s) integrated in the cell line: gene "
                    "name and identifier in CGNC, FlyBase, FPbase, HGNC, MGI, "
                    "RGD, UniProtKB, and VGNC."
                ),
                "keywords": ["integrated", "genetic element", "gene"],
            },
            "tfor": {
                "short_name": "transformant",
                "description": (
                    "What caused the cell line to be transformed: generally a "
                    "virus (with a cross-reference to NCBI taxon identifier), "
                    "a chemical compound (with a cross-reference to ChEBI) or "
                    "a form of irradiation (with a cross-reference to NCIt)."
                ),
                "keywords": [
                    "transformant",
                    "transformation",
                    "virus",
                    "chemical",
                    "irradiation",
                ],
            },
            "vir": {
                "short_name": "virology",
                "description": (
                    "Susceptibility of the cell line to viral infection, "
                    "presence of integrated viruses or any other "
                    "virology-related information."
                ),
                "keywords": [
                    "virology",
                    "viral",
                    "virus",
                    "susceptibility",
                    "infection",
                ],
            },
            "cc": {
                "short_name": "-",
                "description": (
                    "Comment(s). Any content described in fields "
                    "genome-ancestry, hla, registration, sequence-variation, "
                    "anecdotal, biotechnology, breed, caution, "
                    "characteristics, discontinued, donor-info, "
                    "doubling-time, from, group, karyotype, knockout, "
                    "miscellaneous, misspelling, mab-isotype, mab-target, "
                    "msi, omics, population, problematic, resistance, "
                    "senescence, transfected, transformant, virology."
                ),
                "keywords": ["comment", "note", "remark", "observation"],
            },
            "str": {
                "short_name": "-",
                "description": "Short tandem repeat profile.",
                "keywords": [
                    "str",
                    "short tandem repeat",
                    "microsatellite",
                    "profile",
                ],
            },
            "di": {
                "short_name": "-",
                "description": (
                    "Disease(s) suffered by the individual from which the "
                    "cell line originated with its NCI Thesaurus or ORDO "
                    "identifier."
                ),
                "keywords": [
                    "disease",
                    "condition",
                    "leukemia",
                    "lymphoma",
                    "carcinoma",
                    "sarcoma",
                ],
            },
            "din": {
                "short_name": "-",
                "description": (
                    "Disease(s) suffered by the individual from which the "
                    "cell line originated, restricted to diseases having a "
                    "NCI Thesaurus identifier."
                ),
                "keywords": ["disease", "nci", "thesaurus"],
            },
            "dio": {
                "short_name": "-",
                "description": (
                    "Disease(s) suffered by the individual from which the "
                    "cell line originated, restricted to diseases having an "
                    "ORDO identifier."
                ),
                "keywords": ["disease", "ordo"],
            },
            "ox": {
                "short_name": "-",
                "description": (
                    "Species of the individual from which the cell line "
                    "originates with its NCBI taxon identifier."
                ),
                "keywords": [
                    "species",
                    "organism",
                    "human",
                    "mouse",
                    "rat",
                    "ncbi",
                    "taxon",
                ],
            },
            "sx": {
                "short_name": "-",
                "description": (
                    "Sex of the individual from which the cell line originates."
                ),
                "keywords": [
                    "sex",
                    "gender",
                    "male",
                    "female",
                    "man",
                    "woman",
                ],
            },
            "ag": {
                "short_name": "-",
                "description": (
                    "Age at sampling time of the individual from which the "
                    "cell line was established."
                ),
                "keywords": [
                    "age",
                    "aged",
                    "years",
                    "months",
                    "days",
                    "sampling",
                ],
            },
            "oi": {
                "short_name": "-",
                "description": (
                    "Cell line(s) originating from same individual (sister cell lines)."
                ),
                "keywords": [
                    "sister",
                    "sibling",
                    "related",
                    "same individual",
                ],
            },
            "hi": {
                "short_name": "-",
                "description": (
                    "Parent cell line from which the cell line originates."
                ),
                "keywords": ["parent", "derived from"],
            },
            "ch": {
                "short_name": "-",
                "description": (
                    "Cell line(s) originated from the cell line (child cell lines)."
                ),
                "keywords": ["child", "derived", "subclone"],
            },
            "ca": {
                "short_name": "-",
                "description": (
                    "Category to which a cell line belongs, one of 14 defined "
                    "terms. Example: cancer cell line, hybridoma, transformed "
                    "cell line."
                ),
                "keywords": [
                    "category",
                    "cancer cell line",
                    "hybridoma",
                    "transformed",
                    "primary",
                    "immortalized",
                ],
            },
            "dt": {
                "short_name": "-",
                "description": (
                    "Creation date, last modification date and version number "
                    "of the cell line Cellosaurus entry."
                ),
                "keywords": ["date", "creation", "modification", "version"],
            },
            "dtc": {
                "short_name": "-",
                "description": ("Creation date of the cell line Cellosaurus entry."),
                "keywords": [
                    "created",
                    "creation",
                    "established",
                    "founded",
                ],
            },
            "dtu": {
                "short_name": "-",
                "description": (
                    "Last modification date of the cell line Cellosaurus entry."
                ),
                "keywords": [
                    "modified",
                    "modification",
                    "updated",
                    "changed",
                ],
            },
            "dtv": {
                "short_name": "-",
                "description": ("Version number of the cell line Cellosaurus entry."),
                "keywords": ["version", "v"],
            },
        }

        # Special species mappings with NCBI taxon IDs
        self.species_mappings = {
            "human": "ox:9606",
            "homo sapiens": "ox:9606",
            "mouse": "ox:10090",
            "mus musculus": "ox:10090",
            "rat": "ox:10116",
            "rattus norvegicus": "ox:10116",
        }

        # Boolean operator patterns
        self.boolean_patterns = [
            (r"\b(and|&)\b", " AND "),
            (r"\b(or|\|)\b", " OR "),
            (r"\b(not|!)\b", " NOT "),
        ]

        # Wildcard patterns
        self.wildcard_patterns = [
            (r"\*", "*"),
            (r"\?", "?"),
        ]

        # Range query patterns
        self.range_patterns = [
            (
                r"\b(\d+)\s*(?:to|-)\s*(\d+)\s*(hours?|days?|years?)\b",
                r"[\1 TO \2] \3",
            ),
            (
                r"\bbetween\s+(\d+)\s+and\s+(\d+)\s*(hours?|days?|years?)\b",
                r"[\1 TO \2] \3",
            ),
        ]

    def run(self, arguments):
        query = arguments.get("query")
        include_explanation = arguments.get("include_explanation", True)

        if not query:
            return {"status": "error", "error": "`query` parameter is required."}

        return self._convert_query(query, include_explanation)

    def _calculate_similarity(self, term: str, text: str) -> float:
        """
        Calculate similarity between a term and text using SequenceMatcher.
        """
        return SequenceMatcher(None, term.lower(), text.lower()).ratio()

    def _map_term_to_field(self, term: str) -> List[Tuple[str, float, str]]:
        """
        Map a natural language term to Cellosaurus fields based on semantic
        similarity.
        """
        matches = []
        term_lower = term.lower()

        # Direct field tag matches
        if term_lower in self.cellosaurus_fields:
            matches.append((term_lower, 1.0, "direct_field_tag"))

        # Species mappings
        if term_lower in self.species_mappings:
            field_tag = self.species_mappings[term_lower].split(":")[0]
            matches.append((field_tag, 1.0, "species_mapping"))

        # Keyword matching
        for field_tag, field_info in self.cellosaurus_fields.items():
            # Check keywords
            for keyword in field_info["keywords"]:
                if keyword.lower() in term_lower or term_lower in keyword.lower():
                    similarity = self._calculate_similarity(term, keyword)
                    matches.append((field_tag, similarity, "keyword_match:" + keyword))

            # Check description similarity
            desc_similarity = self._calculate_similarity(
                term, field_info["description"]
            )
            if desc_similarity > 0.3:  # Threshold for description matching
                matches.append((field_tag, desc_similarity, "description_match"))

            # Check short name similarity
            if field_info["short_name"] != "-":
                short_similarity = self._calculate_similarity(
                    term, field_info["short_name"]
                )
                if short_similarity > 0.3:
                    matches.append(
                        (
                            field_tag,
                            short_similarity,
                            "short_name_match:" + field_info["short_name"],
                        )
                    )

        # Sort by similarity score (highest first)
        matches.sort(key=lambda x: x[1], reverse=True)
        return matches

    def _extract_field_terms(self, query: str) -> List[Tuple[str, str, float, str]]:
        """
        Extract field-specific terms from the query using semantic mapping.
        """
        terms = []
        query_lower = query.lower()

        # Split query into words and phrases. Boolean operators are Solr syntax,
        # never content: "HeLa cells AND lung" used to map "and" to the
        # anecdotal field by string similarity and emit "anec:and", and to build
        # the adjacent-word phrases "cells and" and "and lung" on top of that,
        # so three of the six conjuncts were the word "and".
        words = [
            w
            for w in re.findall(r"\b\w+\b", query_lower)
            if w not in _BOOLEANS and w not in _GENERIC_NOUNS and w not in _STOPWORDS
        ]

        # Also extract common phrases
        phrases = []
        for i in range(len(words) - 1):
            phrases.append(f"{words[i]} {words[i + 1]}")

        all_terms = words + phrases

        # Map each term to fields
        for term in all_terms:
            if len(term) < 2:  # Skip very short terms
                continue

            field_matches = [
                match
                for match in self._map_term_to_field(term)
                if _is_evidence_of_a_field(match[2])
            ]

            # Take the best match if confidence is high enough
            if field_matches and field_matches[0][1] > 0.4:
                field_tag, confidence, reason = field_matches[0]

                # Handle special cases
                if field_tag == "ox" and term in self.species_mappings:
                    # Use the full species mapping (e.g., "ox:9606")
                    field_tag = self.species_mappings[term]
                    value = ""
                else:
                    value = term

                terms.append((field_tag, value, confidence, reason))

        # Remove duplicates while preserving order
        seen = set()
        unique_terms = []
        for field_tag, value, confidence, reason in terms:
            key = (field_tag, value.lower())
            if key not in seen:
                seen.add(key)
                unique_terms.append((field_tag, value, confidence, reason))

        # A two-word phrase and its own two words are competing readings of the
        # same text, not two independent conditions. AND-ing them made the
        # query strictly narrower than either reading: "human cancer cells"
        # produced ox:9606 AND char:cancer AND cell:cells AND char:"human
        # cancer" AND char:"cancer cells", which matched nothing. Keep a phrase
        # only when neither of its words contributed a term of its own.
        single_word_values = {
            value.lower()
            for _tag, value, _c, _r in unique_terms
            if value and " " not in value
        }
        # A species word ("human", "mouse") maps to ox:<taxid> with no value of
        # its own, so it has to be counted as consumed too, or "mouse liver
        # cancer" kept ox:"mouse liver" beside ox:10090.
        single_word_values |= {
            word for word in words if word in self.species_mappings and " " not in word
        }
        kept = []
        for field_tag, value, confidence, reason in unique_terms:
            if value and " " in value:
                parts = value.lower().split()
                if any(part in single_word_values for part in parts):
                    continue
            # A value identical to the name of the field it is being put in
            # states nothing: `ko:knockout`, `from:from`, `char:characteristics`
            # are no-ops that only narrow the query to nothing.
            if value and value.lower() in self._field_self_names(field_tag):
                continue
            kept.append((field_tag, value, confidence, reason))

        return kept

    def _field_self_names(self, field_tag: str) -> set:
        """The names the field itself goes by, which can never be its value."""
        tag = field_tag.split(":")[0]
        names = {tag}
        info = self.cellosaurus_fields.get(tag) or {}
        canonical = info.get("short_name")
        if canonical and canonical != "-":
            names.add(canonical)
            names.add(canonical.replace("-", " "))
            names.update(canonical.replace("-", " ").split())
        return names

    def _apply_boolean_operators(self, query: str) -> str:
        """Convert natural language boolean operators to Solr syntax."""
        result = query
        for pattern, replacement in self.boolean_patterns:
            result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)
        return result

    def _apply_range_queries(self, query: str) -> str:
        """Convert natural language ranges to Solr range syntax."""
        result = query
        for pattern, replacement in self.range_patterns:
            result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)
        return result

    def _apply_wildcards(self, query: str) -> str:
        """Convert natural language wildcard patterns to Solr syntax."""
        result = query
        for pattern, replacement in self.wildcard_patterns:
            result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)
        return result

    def _construct_solr_query(
        self, terms: List[Tuple[str, str, float, str]], original_query: str
    ) -> str:
        """Construct the final Solr query from extracted terms."""
        if not terms:
            # If no field-specific terms found, return original query as
            # general search
            return self._apply_boolean_operators(original_query.strip())

        # Build field-specific queries
        field_queries = []
        for field_tag, value, _confidence, _reason in terms:
            # Handle special field mappings that already include values
            # (like ox:9606)
            if ":" in field_tag and not value:
                field_queries.append(field_tag)
            elif ":" in field_tag and value:
                # Handle cases like "ox:9606" with additional value
                field_queries.append(
                    f"{field_tag} AND {field_tag.split(':')[0]}:{value}"
                )
            else:
                # Escape special characters in values
                escaped_value = re.sub(r'([+\-&|!(){}[\]^"~*?:\\/])', r"\\\1", value)
                # A multi-word value must be quoted: Lucene reads
                # `char:human cancer` as `char:human` plus a bare term
                # `cancer` on the default field, which is a different query
                # from the one the converter meant to write.
                if " " in escaped_value:
                    escaped_value = f'"{escaped_value}"'
                field_queries.append(f"{field_tag}:{escaped_value}")

        # Words that mapped to no field were dropped from the query entirely,
        # so the answer was about something else: "HeLa cells AND lung" became
        # `site:lung` and returned 4,323 lung lines with no HeLa among the
        # criteria. Keep them as free-text conjuncts instead
        # (`hela AND site:lung` -> 9 HeLa-derived lung lines).
        mapped_values = {value.lower() for _t, value, _c, _r in terms if value}
        mapped_words = set()
        for value in mapped_values:
            mapped_words.update(value.split())
        for word in re.findall(r"\b\w+\b", original_query.lower()):
            if (
                len(word) < 2
                or word in _BOOLEANS
                or word in _GENERIC_NOUNS
                or word in _STOPWORDS
                or word in mapped_words
                or word in self.species_mappings
                or word in field_queries
            ):
                continue
            field_queries.append(word)

        # Join with AND by default (most restrictive)
        if len(field_queries) == 1:
            return field_queries[0]
        else:
            return f"({' AND '.join(field_queries)})"

    def _validate_solr_query(self, query: str) -> Tuple[bool, str]:
        """Basic validation of Solr query syntax."""
        try:
            # Check for balanced parentheses
            paren_count = query.count("(") - query.count(")")
            if paren_count != 0:
                return False, f"Unbalanced parentheses in query: {query}"

            # Check for balanced brackets in ranges
            bracket_count = query.count("[") - query.count("]")
            if bracket_count != 0:
                return False, f"Unbalanced brackets in range query: {query}"

            # Check for empty field queries
            if re.search(r":\s*$", query):
                return False, f"Empty field value in query: {query}"

            # This is a syntax check only: balanced delimiters and no dangling
            # field. It says nothing about whether the query matches anything,
            # and reporting "Valid Solr query" invited the caller to read it as
            # a working query when the conjuncts could match no cell line.
            return (
                True,
                "Syntax check passed (balanced delimiters, no empty field). "
                "Whether the query matches any cell line was not tested: run it "
                "through cellosaurus_search_cell_lines and check results.total.",
            )

        except Exception as e:
            return False, f"Query validation error: {str(e)}"

    def _convert_query(
        self, natural_query: str, include_explanation: bool = True
    ) -> Dict[str, Any]:
        """
        Convert natural language query to Solr syntax using systematic field
        mapping.
        """
        try:
            # Normalize input
            normalized_query = natural_query.lower()
            # Replace common conjunctions with spaces for better term
            # extraction
            normalized_query = re.sub(
                r"\b(with|from|in|of|for)\b", " ", normalized_query
            )
            # Remove extra whitespace
            normalized_query = re.sub(r"\s+", " ", normalized_query)

            # Apply transformations
            processed_query = self._apply_boolean_operators(normalized_query)
            processed_query = self._apply_range_queries(processed_query)
            processed_query = self._apply_wildcards(processed_query)

            # Extract field-specific terms using semantic mapping
            terms = self._extract_field_terms(natural_query)

            # Construct Solr query
            solr_query = self._construct_solr_query(terms, processed_query)

            # Validate the query
            is_valid, validation_msg = self._validate_solr_query(solr_query)

            result = {
                "success": True,
                "original_query": natural_query,
                "solr_query": solr_query,
                "is_valid": is_valid,
                "validation_message": validation_msg,
            }

            if include_explanation:
                result["explanation"] = {
                    "extracted_terms": [
                        {
                            "field": field_tag,
                            "value": value,
                            "confidence": confidence,
                            "match_reason": reason,
                        }
                        for field_tag, value, confidence, reason in terms
                    ],
                    "transformations_applied": [
                        "boolean_operators",
                        "range_queries",
                        "wildcards",
                    ],
                    "available_fields": list(self.cellosaurus_fields.keys()),
                }

            return result

        except Exception as e:
            return {
                "success": False,
                "error": f"Query conversion failed: {e}",
                "original_query": natural_query,
            }


@register_tool("CellosaurusGetCellLineInfoTool")
class CellosaurusGetCellLineInfoTool(BaseTool):
    """
    Tool to get detailed information about a specific cell line using its
    accession number.
    """

    def __init__(self, tool_config, base_url="https://api.cellosaurus.org"):
        super().__init__(tool_config)
        self.base_url = base_url
        self.timeout_seconds = int(os.environ.get("CELLOSAURUS_TIMEOUT", "30"))

    def run(self, arguments):
        accession = arguments.get("accession")
        format_type = arguments.get("format", "json")
        fields = arguments.get("fields")

        if not accession:
            return {"status": "error", "error": "`accession` parameter is required."}

        return self._get_cell_line_info(accession, format_type, fields)

    def _get_cell_line_info(self, accession, format_type, fields):
        """Get detailed cell line information by accession number."""
        try:
            # Validate accession format. A Cellosaurus accession is 'CVCL_'
            # plus four uppercase alphanumeric characters; only 9,838 of the
            # 169,026 cell lines have a digits-only suffix (measured against
            # the service's own index on 2026-12-29), so a digits-only rule
            # hides 94% of the registry -- including rows this family's own
            # search returns, such as CVCL_WH96 ("HeLa 292").
            if not _ACCESSION_RE.match(accession):
                return {
                    "status": "error",
                    "error": (
                        f"'{accession}' is not a Cellosaurus accession: expected "
                        "'CVCL_' plus four uppercase alphanumeric characters, "
                        "e.g. 'CVCL_0030' or 'CVCL_A2EX'."
                    ),
                }

            # Validate format. The API answers 422 for 'fasta' on every
            # accession -- it has no fasta representation of a cell line -- and
            # accepts 'tsv', which was declared nowhere.
            valid_formats = ["json", "xml", "txt", "tsv"]
            if format_type not in valid_formats:
                return {
                    "status": "error",
                    "error": (f"Format must be one of: {', '.join(valid_formats)}"),
                }

            # Validate fields if provided
            if fields is not None:
                if not isinstance(fields, list):
                    return {
                        "status": "error",
                        "error": "Fields must be a list of field names",
                    }

                invalid_fields = set(fields) - CELLOSAURUS_FIELDS

                if invalid_fields:
                    return {
                        "status": "error",
                        "error": (
                            f"Invalid fields: {sorted(invalid_fields)}. Valid "
                            "field tags: " + ", ".join(sorted(CELLOSAURUS_FIELDS))
                        ),
                    }

            # Prepare request parameters
            params = {"format": format_type}
            if fields:
                params["fields"] = ",".join(fields)

            # Make API request. The service selects the representation from the
            # `format` query parameter; sending Accept: application/txt would
            # name a media type that does not exist.
            url = f"{self.base_url}/cell-line/{accession}"

            resp = requests.get(
                url,
                params=params,
                timeout=self.timeout_seconds,
            )
            resp.raise_for_status()

            # Parse response based on format
            if format_type == "json":
                data = resp.json()

                # Extract cell line data from nested structure
                cell_line_data = None
                if isinstance(data, dict) and "Cellosaurus" in data:
                    cellosaurus_data = data["Cellosaurus"]
                    if (
                        "cell-line-list" in cellosaurus_data
                        and cellosaurus_data["cell-line-list"]
                    ):
                        cell_line_data = cellosaurus_data["cell-line-list"][0]

                if not cell_line_data:
                    return {
                        "status": "error",
                        "error": (f"No cell line data found for accession {accession}"),
                    }

                # `fields` is applied by the API (fields=id,ox,ca returns
                # category/name-list/species-list). Filtering the reply again
                # against those abbreviations matched no JSON key and emptied
                # every record, including this tool's own test example.

                publications = _cell_line_publications(cellosaurus_data, cell_line_data)
                answer = {
                    "success": True,
                    "accession": accession,
                    "data": cell_line_data,
                    # The cell line's `reference-list` holds internal
                    # pointers; these are the publications they point at,
                    # with the PubMed ids and DOIs under cross_references.
                    "publications": publications,
                    "format": format_type,
                }
                # A `fields` selection that leaves out the reference tags
                # removes `reference-list` from the reply, and counting it then
                # reported "publication_count": 0 as a fact about the cell
                # line: HeLa (CVCL_0030) carries 83 references but answered 0
                # for fields=["id","ac"], flagged as not truncated. The count
                # is only knowable when references were asked for.
                if fields and not (set(fields) & _REFERENCE_FIELDS):
                    answer["publication_count"] = None
                    answer["publications_requested"] = False
                    answer["publications_note"] = (
                        "Publications were not requested: add 'ref' to 'fields' "
                        "(or omit 'fields') to retrieve them. This answer says "
                        "nothing about how many references the cell line has."
                    )
                else:
                    reference_count = len(cell_line_data.get("reference-list") or [])
                    answer["publication_count"] = reference_count
                    answer["publications_requested"] = True
                    answer["publications_truncated"] = reference_count > len(
                        publications
                    )
                return answer
            else:
                # For non-JSON formats, return the raw content
                return {
                    "success": True,
                    "accession": accession,
                    "data": resp.text,
                    "format": format_type,
                }

        except requests.HTTPError as http_err:
            status = getattr(http_err.response, "status_code", None)
            if status == 404:
                return {
                    "status": "error",
                    "error": f"Cell line with accession {accession} not found",
                }
            return {"status": "error", "error": f"HTTP {status}: {http_err}"}
        except Exception as e:
            return {"status": "error", "error": str(e)}
