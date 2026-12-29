"""
SIGNOR Tool - SIGnaling Network Open Resource

SIGNOR is a database of causal relationships between biological entities
(proteins, chemicals, complexes, phenotypes) in cell signaling. Each
relationship describes how entity A affects entity B through a specific
mechanism (phosphorylation, ubiquitination, transcriptional regulation, etc.).

API: https://signor.uniroma2.it/getData.php (TSV format)
Pathways: https://signor.uniroma2.it/getPathwayData.php
Reference: Licata et al. (2020) Nucleic Acids Research
"""

import threading

import requests
from typing import Dict, Any, List, Optional
from .base_tool import BaseTool
from .exact_match import NotOneRecord, the_one_named
from .species_forms import TAXID_INT, species_params
from .tool_registry import register_tool

SIGNOR_DATA_URL = "https://signor.uniroma2.it/getData.php"
SIGNOR_PATHWAY_URL = "https://signor.uniroma2.it/getPathwayData.php"
UNIPROT_SEARCH_URL = "https://rest.uniprot.org/uniprotkb/search"
MYGENE_QUERY_URL = "https://mygene.info/v3/query"

# The organisms SIGNOR holds, in the order its own pages list them.
SIGNOR_ORGANISMS = {9606: "human", 10090: "mouse", 10116: "rat"}
SIGNOR_HOLDS = ", ".join(f"{n} ({t})" for t, n in SIGNOR_ORGANISMS.items())


def _is_web_page(text: str) -> bool:
    """True when SIGNOR sent markup, which is never data and never a nil answer.

    getData.php raises an uncaught PHP error ('<br /><b>Fatal error</b>: ...')
    for an organism it does not hold, and any outage or maintenance page is
    markup too; an empty result is the plain text 'No result found.'.
    """
    return text.lstrip().startswith("<")


def _service_page_error(text: str, what: str) -> Optional[Dict[str, Any]]:
    """The error for markup where data was expected, or None."""
    if not _is_web_page(text):
        return None
    return {
        "status": "error",
        "error": (
            f"SIGNOR answered the {what} request with a web page instead of data, "
            "so the service is failing rather than holding nothing; try again later."
        ),
    }


def _organism_page_error(text: str, organism: Any) -> Optional[Dict[str, Any]]:
    """Which of the two reasons SIGNOR's markup is, or None when it sent data.

    Reading every page as 'no data for this organism' answered an outage with
    "SIGNOR has no data for organism 9606. It holds human (9606), ...", which
    contradicts itself. An organism SIGNOR does hold cannot be the reason.
    """
    if not _is_web_page(text):
        return None
    try:
        held = int(str(organism).strip()) in SIGNOR_ORGANISMS
    except (TypeError, ValueError):
        held = False
    if held:
        return {
            "status": "error",
            "error": (
                f"SIGNOR answered with a web page instead of data. Organism "
                f"{organism} is one it holds ({SIGNOR_HOLDS}), so the service is "
                "failing rather than missing this organism; try again later."
            ),
        }
    return {
        "status": "error",
        "error": f"SIGNOR has no data for organism {organism}. It holds "
        f"{SIGNOR_HOLDS}.",
    }


_RESOLVED: Dict[tuple, str] = {}
_RESOLVED_LOCK = threading.Lock()
_RESOLVED_MAX = 256


def _gene_names(entry: Dict[str, Any]) -> List[str]:
    """A UniProt entry's gene symbols, the current one first."""
    names = []
    for gene in entry.get("genes") or []:
        names += [gene["geneName"]] if gene.get("geneName") else []
        names += gene.get("synonyms") or []
    return [n["value"] for n in names if n.get("value")]


def _check_synonym(name: str, hit: Dict[str, Any], taxon_id: int) -> None:
    """Raise ``NotOneRecord`` unless NCBI knows the name as this gene's alone.

    UniProt's synonyms are not complete: it has THP for GLI2 only, and NCBI has it
    for UMOD, the Tamm-Horsfall protein.
    """
    accession = hit.get("primaryAccession")
    found = f"UniProt has '{name}' as a synonym of {_gene_names(hit)[0]} ({accession})"
    advice = "Pass the UniProt accession of the one you mean."
    try:
        resp = requests.get(
            MYGENE_QUERY_URL,
            params={
                "q": f'symbol:"{name}" OR alias:"{name}"',
                "species": taxon_id,
                "fields": "symbol,alias,uniprot.Swiss-Prot",
                "size": 100,
            },
            timeout=10,
        )
        resp.raise_for_status()
        genes = resp.json().get("hits") or []
    except Exception:
        raise NotOneRecord(
            f"{found}, but whether other genes have that name too could not be "
            f"checked (MyGene did not answer). {advice}"
        ) from None

    def listed(value):
        return value if isinstance(value, list) else [value] if value else []

    others = [
        gene
        for gene in genes
        if name.casefold()
        in {str(n).casefold() for n in [gene.get("symbol"), *listed(gene.get("alias"))]}
        and accession not in listed((gene.get("uniprot") or {}).get("Swiss-Prot"))
    ]
    if others:
        names = "; ".join(
            " ".join(
                [
                    str(gene.get("symbol")),
                    *(
                        f"({a})"
                        for a in listed((gene.get("uniprot") or {}).get("Swiss-Prot"))
                    ),
                ]
            )
            for gene in others
        )
        raise NotOneRecord(f"{found}, and NCBI as a name of {names}. {advice}")


def _resolve_gene_to_uniprot(gene_symbol: str, taxon_id: int = 9606) -> str:
    """Resolve a gene symbol to a reviewed UniProt accession (cached per process).

    Only a definite answer is cached -- an accession, or a 200 with no hit.
    This was an lru_cache, which also kept the "" returned for a timeout or a
    5xx, so one transient UniProt failure left that gene unresolvable for the
    rest of the process.

    Raises ``NotOneRecord`` when the symbol is a synonym of several genes: SIP1 is
    one of SCAF11, which UniProt lists first, of ZEB2 and of GEMIN2. A synonym
    UniProt gives to one gene is checked against NCBI's (see ``_check_synonym``).
    """
    key = (gene_symbol, taxon_id)
    with _RESOLVED_LOCK:
        if key in _RESOLVED:
            return _RESOLVED[key]
    try:
        resp = requests.get(
            UNIPROT_SEARCH_URL,
            params={
                "query": f"gene_exact:{gene_symbol} AND organism_id:{taxon_id} AND reviewed:true",
                "fields": "accession,gene_names",
                "format": "json",
                "size": 25,
            },
            timeout=10,
        )
        if resp.status_code != 200:
            return ""
        hits = resp.json().get("results", [])
    except Exception:
        return ""
    hit, synonym = (hits[0] if len(hits) == 1 else {}), False
    if hit:
        names = [n.casefold() for n in _gene_names(hit)]
        synonym = gene_symbol.casefold() in names[1:]
    elif hits:
        hit, synonym = the_one_named(
            gene_symbol,
            hits,
            (
                lambda h: _gene_names(h)[:1],
                _gene_names,
            ),
            id_of=lambda h: h.get("primaryAccession"),
            describe=lambda h: (
                f"{(_gene_names(h) or ['unnamed'])[0]} ({h.get('primaryAccession')})"
            ),
            what="UniProt proteins",
            pass_instead="Pass the UniProt accession of the one you mean.",
        )
    if synonym and _gene_names(hit)[0].casefold() != gene_symbol.casefold():
        _check_synonym(gene_symbol, hit, taxon_id)
    accession = hit.get("primaryAccession", "")
    with _RESOLVED_LOCK:
        if len(_RESOLVED) >= _RESOLVED_MAX:
            _RESOLVED.pop(next(iter(_RESOLVED)))
        _RESOLVED[key] = accession
    return accession


# Column names for getData.php TSV response (no header row)
DATA_COLUMNS = [
    "entitya",
    "typea",
    "ida",
    "databasea",
    "entityb",
    "typeb",
    "idb",
    "databaseb",
    "effect",
    "mechanism",
    "residue",
    "sequence",
    "tax_id",
    "cell_data",
    "tissue_data",
    "modulator_complex",
    "target_complex",
    "modificationa",
    "modaseq",
    "modificationb",
    "modbseq",
    "pmid",
    "direct",
    "notes",
    "annotator",
    "sentence",
    "signor_id",
    "score",
]


def _parse_tsv(
    text: str, columns: List[str], has_header: bool = False
) -> List[Dict[str, str]]:
    """Parse TSV text into list of dicts."""
    lines = text.strip().split("\n")
    if not lines:
        return []
    start = 1 if has_header else 0
    results = []
    for line in lines[start:]:
        if not line.strip():
            continue
        fields = line.split("\t")
        row = {}
        for i, col in enumerate(columns):
            row[col] = fields[i].strip() if i < len(fields) else ""
        results.append(row)
    return results


def _format_interaction(row: Dict[str, str]) -> Dict[str, Any]:
    """Convert a parsed TSV row into a structured interaction dict.

    SIGNOR is a curated database of causal statements: each row is a mechanistic
    claim extracted from the literature. Beyond the source/target/effect triple,
    the record carries the curated evidence (``sentence``, ``pmid``, ``notes``,
    ``annotator``), the identifier namespace needed to interpret ``source_id`` /
    ``target_id`` across entity types (``databasea`` / ``databaseb``), and the
    biological context in which the relationship was observed (organism, cell,
    tissue, subcellular location of regulator and target). All of these are
    passed through; ``regulator_location`` / ``target_location`` are only present
    on pathway-relation rows and are null otherwise.
    """
    return {
        "source_entity": row.get("entitya", ""),
        "source_type": row.get("typea", ""),
        "source_id": row.get("ida", ""),
        "source_database": row.get("databasea", "") or None,
        "target_entity": row.get("entityb", ""),
        "target_type": row.get("typeb", ""),
        "target_id": row.get("idb", ""),
        "target_database": row.get("databaseb", "") or None,
        "effect": row.get("effect", ""),
        "mechanism": row.get("mechanism", ""),
        "residue": row.get("residue", "") or None,
        "sequence": row.get("sequence", "") or None,
        "pmid": row.get("pmid", "") or None,
        "direct": row.get("direct", "") == "t",
        "score": float(row["score"]) if row.get("score") else None,
        "signor_id": row.get("signor_id", ""),
        "tax_id": row.get("tax_id", "") or None,
        "cell_data": row.get("cell_data", "") or None,
        "tissue_data": row.get("tissue_data", "") or None,
        "regulator_location": row.get("regulator_location", "") or None,
        "target_location": row.get("target_location", "") or None,
        "sentence": row.get("sentence", "") or None,
        "notes": row.get("notes", "") or None,
        "annotator": row.get("annotator", "") or None,
    }


def _paginate(rows: List[Dict[str, str]], params: Dict[str, Any], default_limit: int):
    """Return a recoverable local page for SIGNOR's unpaginated TSV APIs."""
    limit = params.get("limit", default_limit)
    offset = params.get("offset", 0)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be an integer greater than or equal to 1")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a non-negative integer")
    page = rows[offset : offset + limit]
    next_offset = offset + len(page)
    has_more = next_offset < len(rows)
    return page, {
        "total_interactions": len(rows),
        "returned": len(page),
        "offset": offset,
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
    }


@register_tool("SIGNORTool")
class SIGNORTool(BaseTool):
    """Query SIGNOR for causal signaling relationships and pathways."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])
        self.session = requests.Session()

    def _get_interactions(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Get signaling interactions for a protein/entity."""
        entity_id = (
            params.get("entity_id")
            or params.get("protein")
            or params.get("uniprot_id")
            or ""
        )
        asked_for = entity_id
        organism = params.get("organism", 9606)
        if not entity_id:
            return {
                "status": "error",
                "error": "entity_id parameter is required (e.g., UniProt ID like P04637)",
            }

        resp = self.session.get(
            SIGNOR_DATA_URL,
            params={"organism": organism, "id": entity_id},
            timeout=30,
        )
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"SIGNOR request failed: HTTP {resp.status_code}",
            }

        # Markup is decided before anything else: an outage page used to be read
        # as 'no interactions found', which reports a failure as a nil answer.
        page_error = _organism_page_error(resp.text, organism)
        if page_error:
            return page_error

        # If no results and input looks like a gene symbol, try resolving to UniProt ID
        # The '<!' test main carried here is gone: markup of any shape is
        # already decided above, so what reaches this point is plain text.
        if resp.text.strip() in ("", "No result found."):
            try:
                resolved = _resolve_gene_to_uniprot(entity_id, organism)
            except NotOneRecord as error:
                return {"status": "error", "error": str(error)}
            if resolved and resolved != entity_id:
                resp2 = self.session.get(
                    SIGNOR_DATA_URL,
                    params={"organism": organism, "id": resolved},
                    timeout=30,
                )
                # The second request gets the first request's checks.
                if resp2.status_code == 200:
                    page_error = _organism_page_error(resp2.text, organism)
                    if page_error:
                        return page_error
                if resp2.status_code == 200 and resp2.text.strip() not in (
                    "",
                    "No result found.",
                ):
                    resp = resp2
                    entity_id = resolved
                else:
                    return {
                        "status": "error",
                        "error": f"No interactions found for '{params.get('entity_id') or params.get('protein')}' (resolved to UniProt {resolved}) in organism {organism}. SIGNOR requires UniProt accessions (e.g., P04637 for TP53).",
                    }
            else:
                return {
                    "status": "error",
                    "error": f"No interactions found for '{entity_id}' in organism {organism}. SIGNOR requires UniProt accessions (e.g., P04637 for TP53).",
                }

        rows = _parse_tsv(resp.text, DATA_COLUMNS, has_header=False)
        page, pagination = _paginate(rows, params, 50)
        interactions = [_format_interaction(row) for row in page]
        return {
            "status": "success",
            "data": interactions,
            "metadata": {
                "entity_id": entity_id,
                **({"asked_for": asked_for} if entity_id != asked_for else {}),
                "organism": organism,
                **pagination,
            },
        }

    def _list_pathways(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """List all SIGNOR curated signaling pathways."""
        resp = self.session.get(
            SIGNOR_PATHWAY_URL,
            params={"description": ""},
            timeout=30,
        )
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"SIGNOR pathway list failed: HTTP {resp.status_code}",
            }

        page_error = _service_page_error(resp.text, "pathway list")
        if page_error:
            return page_error

        cols = ["sig_id", "path_name", "path_description", "path_curator"]
        rows = _parse_tsv(resp.text, cols, has_header=True)

        query = params.get("query", "").lower()
        if query:
            rows = [
                r
                for r in rows
                if query in r.get("path_name", "").lower()
                or query in r.get("path_description", "").lower()
            ]

        pathways = [
            {
                "pathway_id": r.get("sig_id", ""),
                "name": r.get("path_name", ""),
                "description": r.get("path_description", "") or None,
                "curator": r.get("path_curator", "") or None,
            }
            for r in rows
        ]
        return {
            "status": "success",
            "data": pathways,
            "metadata": {"total_pathways": len(pathways)},
        }

    def _get_pathway(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Get interactions belonging to a specific SIGNOR pathway."""
        pathway_id = params.get("pathway_id", "")
        if not pathway_id:
            return {
                "status": "error",
                "error": "pathway_id is required (e.g., SIGNOR-AD, SIGNOR-C)",
            }

        resp = self.session.get(
            SIGNOR_PATHWAY_URL,
            params={"pathway": pathway_id, "relations": "only"},
            timeout=30,
        )
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"SIGNOR pathway request failed: HTTP {resp.status_code}",
            }

        page_error = _service_page_error(resp.text, "pathway")
        if page_error:
            return page_error

        if not resp.text.strip():
            return {
                "status": "error",
                "error": f"Pathway '{pathway_id}' not found",
            }

        # Pathway relations have a header row with columns
        path_cols = [
            "pathway_id",
            "pathway_name",
            "entitya",
            "regulator_location",
            "typea",
            "ida",
            "databasea",
            "entityb",
            "target_location",
            "typeb",
            "idb",
            "databaseb",
            "effect",
            "mechanism",
            "residue",
            "sequence",
            "tax_id",
            "cell_data",
            "tissue_data",
            "modulator_complex",
            "target_complex",
            "modificationa",
            "modaseq",
            "modificationb",
            "modbseq",
            "pmid",
            "direct",
            "annotator",
            "sentence",
            "notes",
            "signor_id",
            "score",
        ]
        rows = _parse_tsv(resp.text, path_cols, has_header=True)
        if not rows:
            # getPathwayData.php answers an id it does not know with its header
            # row and nothing else -- 308 bytes, HTTP 200 -- so the emptiness
            # test above (which looks for an empty body) never fired and a
            # misspelled or invented pathway id was reported as a curated
            # pathway holding no relations. Ask SIGNOR's own pathway list which
            # of the two it is; one extra request, and only when the answer is
            # empty.
            return self._empty_pathway_answer(pathway_id)
        page, pagination = _paginate(rows, params, 100)
        interactions = [_format_interaction(row) for row in page]
        return {
            "status": "success",
            "data": interactions,
            "metadata": {
                "pathway_id": pathway_id,
                **pagination,
            },
        }

    def _empty_pathway_answer(self, pathway_id: str) -> Dict[str, Any]:
        """Tell an unknown pathway id apart from one SIGNOR curates no relations for."""
        listing = self._list_pathways({})
        if listing.get("status") != "success":
            return {
                "status": "error",
                "error": (
                    f"SIGNOR returned no relations for pathway '{pathway_id}', and its "
                    "pathway list could not be read to confirm whether that id exists: "
                    f"{listing.get('error')}"
                ),
            }
        known = {str(p.get("pathway_id", "")) for p in listing.get("data", [])}
        if str(pathway_id) not in known:
            matches = [
                p
                for p in known
                if str(pathway_id).strip().lower() in p.lower()
                or p.lower() in str(pathway_id).strip().lower()
            ]
            hint = (
                f" Closest ids SIGNOR lists: {', '.join(sorted(matches)[:5])}."
                if matches
                else ""
            )
            return {
                "status": "error",
                "error": (
                    f"SIGNOR has no pathway '{pathway_id}'. Its pathway list holds "
                    f"{len(known)} ids; get them with SIGNOR_list_pathways.{hint}"
                ),
            }
        return {
            "status": "success",
            "data": [],
            "metadata": {
                "pathway_id": pathway_id,
                "total_interactions": 0,
                "returned": 0,
                "offset": 0,
                "has_more": False,
                "next_offset": None,
                "note": (
                    f"'{pathway_id}' is a pathway SIGNOR lists, but SIGNOR curates no "
                    "causal relations for it. This is an empty pathway, not an "
                    "unknown id."
                ),
            },
        }

    def _connect_proteins(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Get the causal sub-network connecting a set of proteins.

        Uses SIGNOR's ``type=connect`` mode, which returns the curated causal
        relationships linking the supplied protein set via shortest signaling
        paths. Accepts a list of UniProt accessions and an optional path depth
        (``level`` 1-3, default 2).
        """
        proteins = params.get("proteins") or params.get("uniprot_ids") or []
        if isinstance(proteins, str):
            # Allow a delimited string in addition to a list
            proteins = [p.strip() for p in proteins.replace("+", ",").split(",")]
        proteins = [str(p).strip() for p in proteins if str(p).strip()]
        if len(proteins) < 2:
            return {
                "status": "error",
                "error": "At least two UniProt accessions are required in 'proteins' "
                "(e.g., ['P29317', 'Q06124', 'P04049']).",
            }

        try:
            level = int(params.get("level", 2))
        except (TypeError, ValueError):
            level = 2
        if level not in (1, 2, 3):
            return {
                "status": "error",
                "error": f"Invalid level {level}; must be 1, 2, or 3.",
            }

        proteins_param = ",".join(proteins)

        resp = self.session.get(
            SIGNOR_DATA_URL,
            params={"type": "connect", "proteins": proteins_param, "level": level},
            timeout=30,
        )
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"SIGNOR connect request failed: HTTP {resp.status_code}",
            }

        # A PHP error page starts '<br />', so the old '<!' test let it through
        # to the parser, which read its markup as interactions.
        page_error = _service_page_error(resp.text, "connect")
        if page_error:
            return page_error

        text = resp.text.strip()
        if not text or text == "No result found.":
            return {
                "status": "error",
                "error": f"No connecting sub-network found for {proteins} at level {level}. "
                "SIGNOR requires UniProt accessions (e.g., P04637 for TP53) and the "
                "proteins must share curated signaling paths.",
            }

        rows = _parse_tsv(text, DATA_COLUMNS, has_header=False)
        page, pagination = _paginate(rows, params, 200)
        interactions = [_format_interaction(row) for row in page]
        return {
            "status": "success",
            "data": interactions,
            "metadata": {
                "proteins": proteins,
                "level": level,
                **pagination,
            },
        }

    @species_params(organism=TAXID_INT)
    def run(self, params: Dict[str, Any]) -> Dict[str, Any]:
        operation = self.tool_config.get("fields", {}).get("operation", "")
        try:
            if operation == "get_interactions":
                return self._get_interactions(params)
            if operation == "list_pathways":
                return self._list_pathways(params)
            if operation == "get_pathway":
                return self._get_pathway(params)
            if operation == "connect_proteins":
                return self._connect_proteins(params)
        except requests.exceptions.RequestException as exc:
            return {"status": "error", "error": f"SIGNOR request error: {exc}"}
        except Exception as exc:  # noqa: BLE001 - run() must never raise
            return {"status": "error", "error": f"SIGNOR tool error: {exc}"}
        return {"status": "error", "error": f"Unknown operation: {operation}"}
