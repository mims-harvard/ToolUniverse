# kegg_ext_tool.py
"""
KEGG Extended API tool for ToolUniverse.

Provides access to additional KEGG REST API endpoints for gene-pathway links,
pathway gene lists, and compound/metabolite information. Complements the
existing KEGG tools (search, gene info, pathway info, list organisms).

API: https://rest.kegg.jp/
No authentication required. Free public access.
Note: KEGG REST returns tab-separated text, not JSON. This tool parses
the text into structured JSON responses.
"""

import re

import requests
from typing import Any, Dict, List
from .base_tool import BaseTool


KEGG_BASE_URL = "https://rest.kegg.jp"

_PATHWAY_ID = re.compile(r"(?:path:)?([a-z]{2,4})?(\d{5})", re.IGNORECASE)
# Pathways drawn over all organisms: the map, and its enzymes and reactions. The
# ortholog form (ko00010) is not here: KEGG lists its members, as KO numbers.
_REFERENCE_PREFIXES = {"map", "ec", "rn"}

# Cross-reference line prefixes recognized inside a KEGG variant's VARIATION
# block, mapped to the result field they populate. COSF (COSMIC Fusion) and
# OmimVar were added in Fix-R18E-5 (confirmed live in the raw record for
# BCR-ABL, hsa_var:25v1); previously only ClinVar/dbSNP/COSM were captured.
_VARIANT_XREF_FIELDS = {
    "ClinVar:": "clinvar",
    "dbSNP:": "dbsnp",
    "COSM:": "cosmic",
    "COSF:": "cosmic_fusion",
    "OmimVar:": "omim_variant",
}


# KEGG deposits its compound/drug/disease records into PubChem as
# *substances*, so a DBLINKS line "PubChem: 7805" carries a PubChem SID, not
# a CID. Emitting it under the bare key "PubChem" invites callers to feed it
# straight into a CID-based tool, which silently returns a different molecule
# (SID 7805 = KEGG C05443 cholecalciferol, but CID 7805 = 1-bromo-4-
# methylbenzene; SID 4808 = KEGG C01659 acrylamide, but CID 4808 is an
# unrelated C36 compound). Verified live against PubChem PUG-REST:
# /substance/sid/7805/cids -> 5280795 and /substance/sid/4808/cids -> 6579,
# which are the real CIDs for those two compounds. Renaming the key makes the
# namespace explicit at the point the value is produced.
_DBLINK_KEY_RENAMES = {"PubChem": "PubChem_SID"}


def _store_dblink(dblinks: Dict[str, str], raw_key: str, value: str) -> None:
    """Record one KEGG DBLINKS entry under a namespace-explicit key."""
    key = raw_key.strip()
    dblinks[_DBLINK_KEY_RENAMES.get(key, key)] = value.strip()


def _new_kegg_variation(mutation: str) -> Dict[str, Any]:
    """A fresh KEGG variant record with all cross-reference lists empty."""
    return {
        "mutation": mutation,
        "clinvar": [],
        "dbsnp": [],
        "cosmic": [],
        "cosmic_fusion": [],
        "omim_variant": [],
    }


def _parse_tsv_column(text: str, column: int = 0) -> list:
    """Extract a single column from KEGG tab-separated text output."""
    results = []
    for line in text.strip().split("\n"):
        parts = line.strip().split("\t")
        if len(parts) > column:
            results.append(parts[column])
    return results


def _section_lines(raw_field) -> list:
    """Non-empty content lines of one KEGG flat-file section.

    Leading indentation is kept, because KEGG encodes hierarchy with it (the
    CLASS and BRITE blocks nest DG/BR groups by indent level).
    """
    return [line for line in (raw_field or []) if line.strip()]


def _atc_codes(remark_lines) -> list:
    """ATC classification codes carried on a drug's REMARK 'ATC code:' line."""
    codes: list = []
    for line in remark_lines or []:
        stripped = line.strip()
        if stripped.startswith("ATC code:"):
            codes.extend(stripped.split(":", 1)[1].split())
    return codes


def _fetch_pathway_names(organism: str, timeout: int) -> Dict[str, str]:
    """Fetch pathway_id → pathway_name mapping for an organism."""
    url = f"{KEGG_BASE_URL}/list/pathway/{organism}"
    resp = requests.get(url, timeout=timeout)
    if resp.status_code != 200:
        return {}
    pw_names = {}
    for line in resp.text.strip().split("\n"):
        parts = line.strip().split("\t")
        if len(parts) >= 2:
            pw_names[parts[0]] = parts[1]
    return pw_names


def _require_data(response: Any) -> None:
    """Raise unless KEGG sent data; its records and tables never start with "<"."""
    response.raise_for_status()
    text = response.text
    if isinstance(text, str) and text.lstrip()[:1] == "<":
        raise ValueError(
            "KEGG sent a web page instead of data, so this says nothing about the "
            "query. Try again later."
        )


def _brite_branches(node: Dict[str, Any], prefix: str) -> List[Dict[str, Any]]:
    """The highest nodes below ``node`` whose name starts with ``prefix``."""
    found = []
    for child in node.get("children") or []:
        if str(child.get("name", "")).lower().startswith(prefix):
            found.append(child)
        else:
            found.extend(_brite_branches(child, prefix))
    return found


def _brite_to_depth(node: Dict[str, Any], depth: int) -> tuple:
    """(copy of ``node`` with ``depth`` levels below it, nodes cut short)."""
    children = node.get("children")
    if not children:
        return node, 0
    rest = {k: v for k, v in node.items() if k != "children"}
    if depth == 0:
        return {**rest, "hidden_children": len(children)}, 1
    kept, cut = [], 0
    for child in children:
        short, n = _brite_to_depth(child, depth - 1)
        kept.append(short)
        cut += n
    return {**rest, "children": kept}, cut


# With compact=true, a record above this many characters has its long sections cut.
_RECORD_CHARACTERS = 60_000
_SECTION_LINES = 100
# A reply holds the record's text more than twice, and one over 100,000 characters
# is cut on its way to an MCP client.
_LARGE_TEXT = 40_000


def _large_record_note(reply: Dict[str, Any]) -> Dict[str, Any]:
    """Name compact=true in a reply that will be cut, and before the record itself."""
    data = reply.get("data")
    text = data.get("raw_data", "") if isinstance(data, dict) else ""
    if len(text) <= _LARGE_TEXT:
        return reply
    note = (
        f"KEGG's text of this record has {len(text):,} characters. compact=true "
        "leaves it out and shortens very long sections."
    )
    metadata = {**reply.get("metadata", {}), "note": note}
    return {"status": reply["status"], "metadata": metadata, "data": data}


def _compact_record(reply: Dict[str, Any]) -> Dict[str, Any]:
    """Send a KEGG record once, and say which long sections were cut.

    An enzyme lists its genes in thousands of organisms: 400,000 characters by
    section (raw_fields) and the same again as text (raw_data).
    """
    data = reply.get("data")
    if not isinstance(data, dict) or "raw_data" not in data:
        return reply
    del data["raw_data"]
    note = "compact=true left out raw_data, KEGG's original text of the record."
    fields = data["raw_fields"]
    size = sum(len(line) for lines in fields.values() for line in lines)
    cut = {name: len(lines) for name, lines in fields.items()}
    cut = {name: lines for name, lines in cut.items() if lines > _SECTION_LINES}
    if cut and size > _RECORD_CHARACTERS:
        data["raw_fields"] = {
            name: lines[:_SECTION_LINES] for name, lines in fields.items()
        }
        data["raw_fields_cut"] = {
            name: {"lines": lines, "shown": _SECTION_LINES}
            for name, lines in cut.items()
        }
        note += (
            f" Long sections of raw_fields ({', '.join(cut)}) show their first "
            f"{_SECTION_LINES} lines."
        )
    reply.setdefault("metadata", {})["note"] = note
    return reply


class KEGGExtTool(BaseTool):
    """
    Tool for KEGG REST API extended endpoints providing gene-pathway links,
    pathway gene lists, and compound details.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "get_gene_pathways")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the KEGG API call."""
        try:
            reply = self._query(arguments)
            if arguments.get("compact"):
                return _compact_record(reply)
            return _large_record_note(reply)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"KEGG API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to KEGG REST API"}
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            if code == 404:
                if self.endpoint == "get_brite_hierarchy":
                    # Fix-R18E-4: some BRITE files are KEGG's "(table)"-type
                    # hierarchies (e.g. br08341, Pharmacogenomic
                    # biomarkers), published only as flat text/HTML
                    # upstream with no JSON tree representation -- their
                    # /get/br:{id}/json endpoint 404s even though the
                    # hierarchy itself exists and KEGG_list_brite_hierarchies
                    # happily lists it (confirmed live via curl). A bare
                    # "not found" wrongly implies the hierarchy_id itself
                    # is wrong.
                    hid = arguments.get("hierarchy_id", "")
                    return {
                        "status": "error",
                        "error": (
                            f"KEGG BRITE hierarchy '{hid}' has no JSON tree "
                            "representation (HTTP 404). This is common for "
                            "KEGG's table-type BRITE files, which are only "
                            "published as flat text/HTML upstream -- it "
                            "does not necessarily mean hierarchy_id is "
                            "wrong."
                        ),
                    }
                return {"status": "error", "error": "KEGG entry not found"}
            return {"status": "error", "error": f"KEGG API HTTP error: {code}"}
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying KEGG: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint."""
        if self.endpoint == "get_gene_pathways":
            return self._get_gene_pathways(arguments)
        elif self.endpoint == "get_pathway_genes":
            return self._get_pathway_genes(arguments)
        elif self.endpoint == "get_compound":
            return self._get_compound(arguments)
        elif self.endpoint == "find_compound":
            return self._find_compound(arguments)
        elif self.endpoint == "list_brite":
            return self._list_brite(arguments)
        elif self.endpoint == "get_brite_hierarchy":
            return self._get_brite_hierarchy(arguments)
        elif self.endpoint == "search_disease":
            return self._search_disease(arguments)
        elif self.endpoint == "get_disease":
            return self._get_disease(arguments)
        elif self.endpoint == "get_disease_genes":
            return self._get_disease_genes(arguments)
        elif self.endpoint == "search_drug":
            return self._search_drug(arguments)
        elif self.endpoint == "get_drug":
            return self._get_drug(arguments)
        elif self.endpoint == "get_drug_targets":
            return self._get_drug_targets(arguments)
        elif self.endpoint == "search_network":
            return self._search_network(arguments)
        elif self.endpoint == "get_network":
            return self._get_network(arguments)
        elif self.endpoint == "search_variant":
            return self._search_variant(arguments)
        elif self.endpoint == "get_variant":
            return self._get_variant(arguments)
        elif self.endpoint == "conv_ids":
            return self._conv_ids(arguments)
        elif self.endpoint == "link_entries":
            return self._link_entries(arguments)
        elif self.endpoint == "get_module":
            return self._get_module(arguments)
        elif self.endpoint == "get_reaction":
            return self._get_reaction(arguments)
        elif self.endpoint == "get_enzyme":
            return self._get_enzyme(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _resolve_gene_symbol(self, symbol: str, organism: str = "hsa") -> str:
        """Resolve gene symbol (e.g. TP53) to KEGG gene ID (e.g. hsa:7157).

        Parses /find results and matches by exact gene symbol (case-insensitive).
        """
        url = f"{KEGG_BASE_URL}/find/{organism}/{symbol}"
        resp = requests.get(url, timeout=self.timeout)
        if resp.status_code != 200 or not resp.text.strip():
            return ""
        symbol_upper = symbol.upper()
        for line in resp.text.strip().split("\n"):
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            kegg_id = parts[0].strip()
            # Format: "SYMBOL1, SYN2, SYN3; description"
            annotation = parts[1].split(";")[0]
            symbols = [s.strip().upper() for s in annotation.split(",")]
            if symbol_upper in symbols:
                return kegg_id
        return ""

    def _get_gene_pathways(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get all KEGG pathways that a gene participates in."""
        gene_id = (
            arguments.get("gene_id")
            or arguments.get("gene_symbol")
            or arguments.get("gene")
            or ""
        )
        if not gene_id:
            return {
                "status": "error",
                "error": "gene_id is required (e.g., 'hsa:7157' for human TP53). You may also pass gene_symbol='TP53'.",
            }

        # Auto-resolve gene symbol to KEGG ID (e.g. TP53 → hsa:7157)
        organism = arguments.get("organism", "hsa")
        if ":" not in gene_id:
            resolved = self._resolve_gene_symbol(gene_id, organism)
            if not resolved:
                return {
                    "status": "error",
                    "error": f"Could not resolve gene symbol '{gene_id}' to a KEGG gene ID for organism '{organism}'. Use KEGG format 'hsa:7157' directly, or verify the gene symbol.",
                }
            gene_id = resolved
        else:
            # Fix-R15C-2: a caller can plausibly pass "org:SYMBOL" (e.g.
            # "bta:DGAT1") by analogy with the documented "hsa:7157" format,
            # assuming the part after the colon is a gene identifier of any
            # kind. KEGG's numeric gene IDs are org-specific and don't match
            # symbols, so link/pathway silently returns zero rows for a
            # symbol -- confirmed live: "bta:DGAT1" -> pathway_count 0, while
            # the equivalent gene_symbol="DGAT1", organism="bta" resolves to
            # "bta:282609" and returns 4 real pathways. Detect this shape
            # (non-numeric ID part) and resolve it the same way as the
            # bare-symbol branch above, instead of returning a silently
            # empty "no pathways" result that looks like a real negative.
            org_prefix, _, id_part = gene_id.partition(":")
            if id_part and not id_part.isdigit():
                resolved = self._resolve_gene_symbol(id_part, org_prefix)
                if not resolved:
                    return {
                        "status": "error",
                        "error": (
                            f"'{gene_id}' looks like 'organism:SYMBOL' rather than a KEGG "
                            f"numeric gene ID, and '{id_part}' could not be resolved to one "
                            f"for organism '{org_prefix}'. Use KEGG format '{org_prefix}:7157' "
                            f"directly, or pass gene_symbol='{id_part}', organism='{org_prefix}'."
                        ),
                    }
                gene_id = resolved

        # Get pathway links for this gene
        url = f"{KEGG_BASE_URL}/link/pathway/{gene_id}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        pathway_ids = _parse_tsv_column(response.text, column=1)

        if not pathway_ids:
            # /link/pathway answers HTTP 200 with an empty body both for a gene
            # KEGG files in no pathway (hsa:79712) and for a gene it does not
            # hold at all (hsa:99999999, or the human Entrez id under another
            # organism's code: mmu:7157). Both read as "this gene is in 0 KEGG
            # pathways", which for the second is an answer about a gene that
            # does not exist. KEGG's own entry endpoint tells them apart; one
            # extra request, and only when there are no links.
            entry = requests.get(f"{KEGG_BASE_URL}/get/{gene_id}", timeout=self.timeout)
            if entry.status_code in (400, 404):
                org_prefix, _, id_part = gene_id.partition(":")
                return {
                    "status": "error",
                    "error": (
                        f"KEGG has no gene {gene_id}, so it has no pathways rather "
                        f"than none recorded. Check that '{id_part}' is the gene ID "
                        f"organism '{org_prefix}' uses -- KEGG gene IDs are "
                        "organism-specific, so a human Entrez ID does not name the "
                        "same gene under 'mmu' or 'rno'. Pass gene_symbol with "
                        "organism to look the ID up by symbol."
                    ),
                }
            return {
                "status": "success",
                "data": {
                    "gene_id": gene_id,
                    "pathway_count": 0,
                    "pathways": [],
                },
                "metadata": {
                    "source": "KEGG REST API",
                    "gene_id": gene_id,
                    "note": (
                        f"KEGG holds an entry for {gene_id} but files it in no "
                        "pathway. This is a real empty result, not an unknown gene."
                    ),
                },
            }

        # Batch-fetch pathway names for this organism
        org = gene_id.split(":")[0]
        pw_names = _fetch_pathway_names(org, self.timeout)

        pathway_details = []
        for pw_id in pathway_ids:
            name = pw_names.get(pw_id) or pw_names.get(pw_id.replace("path:", ""), "")
            pathway_details.append({"pathway_id": pw_id, "pathway_name": name})

        return {
            "status": "success",
            "data": {
                "gene_id": gene_id,
                "pathway_count": len(pathway_details),
                "pathways": pathway_details,
            },
            "metadata": {
                "source": "KEGG REST API",
                "gene_id": gene_id,
            },
        }

    def _get_pathway_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get all genes in a KEGG pathway, with their symbols."""
        given = str(arguments.get("pathway_id") or "").strip()
        parsed = _PATHWAY_ID.fullmatch(given)
        if not parsed:
            return {
                "status": "error",
                "error": (
                    f"'{given}' is not a KEGG pathway ID. Use an organism code and "
                    "five digits (hsa04115 is p53 signaling in human); find the ID "
                    "with kegg_search_pathway."
                ),
            }
        # map04910, what a KEGG search returns, is the drawing shared by all
        # organisms. It has no genes of its own; hsa04910 has the human ones.
        org = (parsed.group(1) or "map").lower()
        reference = org in _REFERENCE_PREFIXES
        if reference:
            org = str(arguments.get("organism") or "hsa").strip().lower()
        pathway_id = f"{org}{parsed.group(2)}"

        response = requests.get(
            f"{KEGG_BASE_URL}/get/{pathway_id}", timeout=self.timeout
        )
        if response.status_code in (400, 404):
            return {
                "status": "error",
                "error": (
                    f"KEGG has no pathway {pathway_id}: organism '{org}' does not "
                    "have this pathway, or the code or number is wrong. Codes: "
                    "hsa=human, mmu=mouse, rno=rat, dre=zebrafish, eco=E. coli."
                ),
            }
        _require_data(response)

        genes, symbols, name, section = [], [], "", ""
        for line in response.text.split("\n"):
            section = line[:12].strip() or section
            text = line[12:].strip()
            if section == "NAME" and text:
                name = text
            elif section == "GENE" and text:
                gene, _, rest = text.partition("  ")
                symbol, semicolon, _ = rest.partition(";")
                genes.append(f"{org}:{gene}")
                symbols.append(symbol.strip() if semicolon else None)

        metadata = {
            "source": "KEGG REST API",
            "pathway_id": pathway_id,
            "organism": org,
        }
        if not genes:
            # Overview maps (hsa01100) and ortholog pathways (ko00010) have
            # members, but their entry has no GENE section.
            response = requests.get(
                f"{KEGG_BASE_URL}/link/{org}/{pathway_id}", timeout=self.timeout
            )
            _require_data(response)
            rows = [line.split("\t") for line in response.text.splitlines()]
            genes = [row[1].strip() for row in rows if len(row) >= 2]
            symbols = [None] * len(genes)
            if genes:
                metadata["symbols_note"] = (
                    f"KEGG's entry for {pathway_id} does not list its members, so "
                    "their IDs come from KEGG's link table, which has no symbols."
                )
        if reference:
            metadata["note"] = (
                f"{given} is KEGG's reference pathway, which lists no genes. These "
                f"are the genes of {pathway_id}; set organism for another species."
            )
        return {
            "status": "success",
            "data": {
                "pathway_id": pathway_id,
                "pathway_name": name,
                "gene_count": len(genes),
                "genes": genes,
                "gene_symbols": symbols,
            },
            "metadata": metadata,
        }

    def _get_compound(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get KEGG compound/metabolite details."""
        compound_id = arguments.get("compound_id", "")
        if not compound_id:
            return {
                "status": "error",
                "error": "compound_id is required (e.g., 'C00002' for ATP)",
            }

        # Ensure proper KEGG compound format
        if not compound_id.startswith("C"):
            compound_id = f"C{compound_id}"

        url = f"{KEGG_BASE_URL}/get/{compound_id}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        text = response.text
        if not text.strip():
            return {"status": "error", "error": f"Compound not found: {compound_id}"}

        # Parse KEGG flat file format. Keep the generic field map as part of
        # the response so new or less-common KEGG sections cannot disappear
        # merely because the hand-written structured parser does not know them.
        fields = self._parse_kegg_record(text)
        result = {
            "compound_id": compound_id,
            "names": [],
            "formula": None,
            "exact_mass": None,
            "mol_weight": None,
            "pathways": {},
            "enzymes": [],
            "dblinks": {},
            "reactions": fields.get("REACTION", []),
            "modules": fields.get("MODULE", []),
            "networks": fields.get("NETWORK", []),
            "brite": fields.get("BRITE", []),
            "atoms": fields.get("ATOM", []),
            "bonds": fields.get("BOND", []),
            "raw_fields": fields,
            "raw_data": text,
        }

        current_field = None
        for line in text.split("\n"):
            if line.startswith("NAME"):
                current_field = "NAME"
                name = line[12:].strip().rstrip(";")
                if name:
                    result["names"].append(name)
            elif line.startswith("FORMULA"):
                result["formula"] = line[12:].strip()
                current_field = None
            elif line.startswith("EXACT_MASS"):
                try:
                    result["exact_mass"] = float(line[12:].strip())
                except ValueError:
                    result["exact_mass"] = line[12:].strip()
                current_field = None
            elif line.startswith("MOL_WEIGHT"):
                try:
                    result["mol_weight"] = float(line[12:].strip())
                except ValueError:
                    result["mol_weight"] = line[12:].strip()
                current_field = None
            elif line.startswith("PATHWAY"):
                current_field = "PATHWAY"
                parts = line[12:].strip().split("  ", 1)
                if len(parts) >= 2:
                    result["pathways"][parts[0].strip()] = parts[1].strip()
                elif parts:
                    result["pathways"][parts[0].strip()] = ""
            elif line.startswith("ENZYME"):
                current_field = "ENZYME"
                enzymes = line[12:].strip().split()
                result["enzymes"].extend(enzymes)
            elif line.startswith("DBLINKS"):
                current_field = "DBLINKS"
                parts = line[12:].strip().split(": ", 1)
                if len(parts) == 2:
                    _store_dblink(result["dblinks"], parts[0], parts[1])
            elif line.startswith("REMARK"):
                result["remark"] = line[12:].strip()
                current_field = None
            elif line.startswith("///"):
                break
            elif line.startswith("            "):
                content = line[12:].strip()
                if current_field == "NAME":
                    name = content.rstrip(";")
                    if name:
                        result["names"].append(name)
                elif current_field == "PATHWAY":
                    parts = content.split("  ", 1)
                    if len(parts) >= 2:
                        result["pathways"][parts[0].strip()] = parts[1].strip()
                elif current_field == "ENZYME":
                    result["enzymes"].extend(content.split())
                elif current_field == "DBLINKS":
                    parts = content.split(": ", 1)
                    if len(parts) == 2:
                        _store_dblink(result["dblinks"], parts[0], parts[1])
            else:
                # New field we don't specifically handle
                current_field = None

        return {
            "status": "success",
            "data": result,
            "metadata": {
                "source": "KEGG REST API",
                "compound_id": compound_id,
                "returned_fields": list(fields),
                "all_upstream_fields_preserved": True,
            },
        }

    def _find_compound(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search the KEGG COMPOUND database (metabolite identification).

        Inverse of get_compound: starting from an MS peak mass, a molecular
        weight range, a molecular formula, or a name keyword, return candidate
        KEGG compound IDs. Uses the KEGG /find/compound endpoint.

        Supported query fields (provide exactly one):
          - exact_mass: monoisotopic mass, single value (e.g. 174.05) or a
            range "300-310" (.../find/compound/<value>/exact_mass)
          - mol_weight: average molecular weight, single value or range
            (.../find/compound/<value>/mol_weight)
          - formula: molecular formula (.../find/compound/<formula>/formula)
          - name / query: name or keyword (.../find/compound/<keyword>)
        """
        exact_mass = arguments.get("exact_mass")
        mol_weight = arguments.get("mol_weight")
        formula = arguments.get("formula")
        keyword = arguments.get("name") or arguments.get("query")

        provided = [
            label
            for label, val in (
                ("exact_mass", exact_mass),
                ("mol_weight", mol_weight),
                ("formula", formula),
                ("name", keyword),
            )
            if val is not None and str(val).strip() != ""
        ]
        if not provided:
            return {
                "status": "error",
                "error": "One search field is required: exact_mass (e.g. 174.05 or '300-310'), "
                "mol_weight (e.g. '300-310'), formula (e.g. 'C6H12O6'), or name (e.g. 'caffeine').",
            }
        if len(provided) > 1:
            return {
                "status": "error",
                "error": f"Provide exactly one search field, got {len(provided)}: "
                f"{', '.join(provided)}. exact_mass, mol_weight, formula and name are mutually exclusive.",
            }

        search_field = provided[0]
        if search_field == "exact_mass":
            value = str(exact_mass).strip()
            url = f"{KEGG_BASE_URL}/find/compound/{value}/exact_mass"
        elif search_field == "mol_weight":
            value = str(mol_weight).strip()
            url = f"{KEGG_BASE_URL}/find/compound/{value}/mol_weight"
        elif search_field == "formula":
            value = str(formula).strip()
            url = f"{KEGG_BASE_URL}/find/compound/{value}/formula"
        else:
            value = str(keyword).strip()
            url = f"{KEGG_BASE_URL}/find/compound/{value}"

        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        compounds = []
        for line in response.text.strip().split("\n"):
            if not line.strip():
                continue
            parts = line.split("\t", 1)
            cid = parts[0].strip().replace("cpd:", "")
            description = parts[1].strip() if len(parts) > 1 else ""
            compounds.append({"compound_id": cid, "description": description})

        total_results = len(compounds)
        offset = max(int(arguments.get("offset") or 0), 0)
        max_results = arguments.get("max_results")
        if max_results is None:
            visible_compounds = compounds[offset:]
        else:
            visible_compounds = compounds[offset : offset + max(int(max_results), 1)]
        has_more = offset + len(visible_compounds) < total_results

        return {
            "status": "success",
            "data": {
                "search_field": search_field,
                "query": value,
                "count": len(visible_compounds),
                "total_results": total_results,
                "offset": offset,
                "has_more": has_more,
                "truncated": has_more,
                "next_offset": offset + len(visible_compounds) if has_more else None,
                "compounds": visible_compounds,
            },
            "metadata": {
                "source": "KEGG COMPOUND (find)",
                "search_field": search_field,
                "query": value,
                "total_results": total_results,
                "returned": len(visible_compounds),
                "offset": offset,
                "has_more": has_more,
                "truncated": has_more,
                "next_offset": offset + len(visible_compounds) if has_more else None,
            },
        }

    def _list_brite(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List all available KEGG BRITE hierarchy classifications."""
        url = f"{KEGG_BASE_URL}/list/brite"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        hierarchies = []
        for line in response.text.strip().split("\n"):
            if line.strip():
                parts = line.strip().split("\t", 1)
                if len(parts) >= 2:
                    hierarchies.append(
                        {
                            "hierarchy_id": parts[0].strip(),
                            "name": parts[1].strip(),
                        }
                    )
                elif parts:
                    hierarchies.append(
                        {
                            "hierarchy_id": parts[0].strip(),
                            "name": "",
                        }
                    )

        return {
            "status": "success",
            "data": {
                "hierarchy_count": len(hierarchies),
                "hierarchies": hierarchies,
            },
            "metadata": {
                "source": "KEGG BRITE",
            },
        }

    def _get_brite_hierarchy(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a specific KEGG BRITE hierarchy as a JSON tree."""
        hierarchy_id = arguments.get("hierarchy_id", "")
        if not hierarchy_id:
            return {
                "status": "error",
                "error": "hierarchy_id is required (e.g., 'ko01000' for Enzymes)",
            }

        # KEGG BRITE JSON endpoint requires br: prefix
        url = f"{KEGG_BASE_URL}/get/br:{hierarchy_id}/json"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        if not response.text.strip():
            return {
                "status": "error",
                "error": f"BRITE hierarchy not found: {hierarchy_id}",
            }

        tree = response.json()
        metadata: Dict[str, Any] = {
            "source": "KEGG BRITE",
            "hierarchy_id": hierarchy_id,
        }

        branch = str(arguments.get("branch") or "").strip()
        if branch:
            tree_name = tree.get("name")
            matches = _brite_branches(tree, branch.lower())
            if not matches:
                return {
                    "status": "error",
                    "error": (
                        f"No node of {hierarchy_id} has a name that starts with "
                        f"'{branch}'. Call again with max_depth=1 or 2 to see the names."
                    ),
                }
            tree = {"name": tree_name, "children": matches}
            metadata["branch"] = branch

        max_depth = arguments.get("max_depth")
        if max_depth is not None:
            if (
                isinstance(max_depth, bool)
                or not isinstance(max_depth, int)
                or max_depth < 1
            ):
                return {
                    "status": "error",
                    "error": "max_depth must be a positive integer",
                }
            tree, cut = _brite_to_depth(tree, max_depth)
            metadata["max_depth"] = max_depth
            metadata["nodes_with_hidden_children"] = cut

        return {"status": "success", "data": tree, "metadata": metadata}

    # --- KEGG Disease endpoints ---

    def _search_disease(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search KEGG disease database by keyword."""
        keyword = arguments.get("keyword") or arguments.get("query", "")
        if not keyword:
            return {
                "status": "error",
                "error": "keyword or query is required (e.g., 'leukemia', 'diabetes')",
            }

        url = f"{KEGG_BASE_URL}/find/disease/{keyword}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        diseases = []
        for line in response.text.strip().split("\n"):
            if line.strip():
                parts = line.strip().split("\t", 1)
                if len(parts) >= 2:
                    disease_id = parts[0].strip().replace("ds:", "")
                    diseases.append(
                        {"disease_id": disease_id, "name": parts[1].strip()}
                    )

        max_results = arguments.get("max_results", 25)
        offset = arguments.get("offset", 0)
        if (
            isinstance(max_results, bool)
            or not isinstance(max_results, int)
            or max_results < 1
        ):
            return {
                "status": "error",
                "error": "max_results must be a positive integer",
            }
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"status": "error", "error": "offset must be a non-negative integer"}
        total = len(diseases)
        diseases = diseases[offset : offset + max_results]
        has_more = offset + len(diseases) < total

        return {
            "status": "success",
            "data": diseases,
            "metadata": {
                "source": "KEGG Disease",
                "keyword": keyword,
                "total": total,
                "returned": len(diseases),
                "offset": offset,
                "limit": max_results,
                "has_more": has_more,
                "next_offset": offset + len(diseases) if has_more else None,
                "result_set_complete": offset == 0 and len(diseases) == total,
            },
        }

    def _get_disease(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed KEGG disease information."""
        disease_id = arguments.get("disease_id", "")
        if not disease_id:
            return {
                "status": "error",
                "error": "disease_id is required (e.g., 'H00001')",
            }

        url = f"{KEGG_BASE_URL}/get/{disease_id}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        text = response.text
        if not text.strip():
            return {"status": "error", "error": f"Disease not found: {disease_id}"}

        result = {
            "disease_id": disease_id,
            "names": [],
            "category": None,
            "description": None,
            "genes": [],
            "pathways": {},
            "drugs": [],
            "dblinks": {},
            "references": [],
        }

        current_field = None
        for line in text.split("\n"):
            if line.startswith("NAME"):
                current_field = "NAME"
                name = line[12:].strip().rstrip(";")
                if name:
                    result["names"].append(name)
            elif line.startswith("DESCRIPTION"):
                current_field = "DESCRIPTION"
                result["description"] = line[12:].strip()
            elif line.startswith("CATEGORY"):
                result["category"] = line[12:].strip()
                current_field = None
            elif line.startswith("GENE"):
                current_field = "GENE"
                gene_line = line[12:].strip()
                if gene_line:
                    result["genes"].append(gene_line)
            elif line.startswith(("PATHWAY", "DIS_PATHWAY")):
                # Fix-R18E-2: a KEGG disease flat file uses the field name
                # DIS_PATHWAY (not PATHWAY) for its associated pathways --
                # confirmed live via raw curl for H00004 (chronic myeloid
                # leukemia), whose real DIS_PATHWAY entry was silently
                # unrecognized and dropped entirely.
                current_field = "PATHWAY"
                parts = line[12:].strip().split("  ", 1)
                if len(parts) >= 2:
                    result["pathways"][parts[0].strip()] = parts[1].strip()
            elif line.startswith("DRUG"):
                current_field = "DRUG"
                drug_line = line[12:].strip()
                if drug_line:
                    result["drugs"].append(drug_line)
            elif line.startswith("DBLINKS"):
                current_field = "DBLINKS"
                parts = line[12:].strip().split(": ", 1)
                if len(parts) == 2:
                    _store_dblink(result["dblinks"], parts[0], parts[1])
            elif line.startswith("REFERENCE"):
                current_field = "REFERENCE"
                ref = line[12:].strip()
                if ref:
                    result["references"].append(ref)
            elif line.startswith("///"):
                break
            elif line.startswith("            "):
                content = line[12:].strip()
                if current_field == "NAME":
                    name = content.rstrip(";")
                    if name:
                        result["names"].append(name)
                elif current_field == "DESCRIPTION":
                    result["description"] = (
                        (result["description"] or "") + " " + content
                    )
                elif current_field == "GENE":
                    result["genes"].append(content)
                elif current_field == "PATHWAY":
                    parts = content.split("  ", 1)
                    if len(parts) >= 2:
                        result["pathways"][parts[0].strip()] = parts[1].strip()
                elif current_field == "DRUG":
                    result["drugs"].append(content)
                elif current_field == "DBLINKS":
                    parts = content.split(": ", 1)
                    if len(parts) == 2:
                        _store_dblink(result["dblinks"], parts[0], parts[1])
                elif current_field == "REFERENCE":
                    result["references"].append(content)
            else:
                current_field = None

        # NETWORK (the KEGG perturbed-network entries a disease maps to, e.g.
        # nt06276 for chronic myeloid leukemia) and BRITE were dropped by the
        # loop above, though a sibling handler's own comment assumes
        # KEGG_get_disease surfaces a NETWORK field. Surface them from the
        # generic field map, with raw_fields / raw_data as a completeness
        # catch-all. The nt###### ids are accepted directly by KEGG_get_network.
        raw = self._parse_kegg_record(text)
        result["networks"] = _section_lines(raw.get("NETWORK"))
        result["brite"] = raw.get("BRITE", [])
        result["raw_fields"] = raw
        result["raw_data"] = text

        return {
            "status": "success",
            "data": result,
            "metadata": {"source": "KEGG Disease", "disease_id": disease_id},
        }

    def _get_disease_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get genes linked to a KEGG disease."""
        disease_id = arguments.get("disease_id", "")
        if not disease_id:
            return {
                "status": "error",
                "error": "disease_id is required (e.g., 'H00001')",
            }

        url = f"{KEGG_BASE_URL}/link/hsa/{disease_id}"
        organism = arguments.get("organism", "hsa")
        if organism != "hsa":
            url = f"{KEGG_BASE_URL}/link/{organism}/{disease_id}"

        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        genes = []
        for line in response.text.strip().split("\n"):
            if line.strip():
                parts = line.strip().split("\t")
                if len(parts) >= 2:
                    genes.append(parts[1])

        return {
            "status": "success",
            "data": {
                "disease_id": disease_id,
                "gene_count": len(genes),
                "genes": genes,
            },
            "metadata": {
                "source": "KEGG Disease",
                "disease_id": disease_id,
                "organism": organism,
            },
        }

    # --- KEGG Drug endpoints ---

    def _search_drug(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search KEGG drug database by keyword."""
        keyword = arguments.get("keyword", "")
        if not keyword:
            return {
                "status": "error",
                "error": "keyword is required (e.g., 'aspirin', 'imatinib')",
            }

        url = f"{KEGG_BASE_URL}/find/drug/{keyword}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        drugs = []
        for line in response.text.strip().split("\n"):
            if line.strip():
                parts = line.strip().split("\t", 1)
                if len(parts) >= 2:
                    drug_id = parts[0].strip().replace("dr:", "")
                    drugs.append({"drug_id": drug_id, "name": parts[1].strip()})

        max_results = arguments.get("max_results", 25)
        drugs = drugs[:max_results]

        return {
            "status": "success",
            "data": drugs,
            "metadata": {
                "source": "KEGG Drug",
                "keyword": keyword,
                "total": len(drugs),
            },
        }

    def _get_drug(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed KEGG drug information."""
        drug_id = arguments.get("drug_id", "")
        if not drug_id:
            return {
                "status": "error",
                "error": "drug_id is required (e.g., 'D00109' for aspirin)",
            }

        url = f"{KEGG_BASE_URL}/get/{drug_id}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        text = response.text
        if not text.strip():
            return {"status": "error", "error": f"Drug not found: {drug_id}"}

        result = {
            "drug_id": drug_id,
            "names": [],
            "formula": None,
            "exact_mass": None,
            "mol_weight": None,
            "targets": [],
            "pathways": {},
            "diseases": [],
            "dblinks": {},
            "efficacy": None,
            "product": [],
        }

        current_field = None
        for line in text.split("\n"):
            if line.startswith("NAME"):
                current_field = "NAME"
                name = line[12:].strip().rstrip(";")
                if name:
                    result["names"].append(name)
            elif line.startswith("FORMULA"):
                result["formula"] = line[12:].strip()
                current_field = None
            elif line.startswith("EXACT_MASS"):
                try:
                    result["exact_mass"] = float(line[12:].strip())
                except ValueError:
                    result["exact_mass"] = line[12:].strip()
                current_field = None
            elif line.startswith("MOL_WEIGHT"):
                try:
                    result["mol_weight"] = float(line[12:].strip())
                except ValueError:
                    result["mol_weight"] = line[12:].strip()
                current_field = None
            elif line.startswith("TARGET"):
                current_field = "TARGET"
                target_line = line[12:].strip()
                if target_line:
                    result["targets"].append(target_line)
            elif line.startswith(("PATHWAY", "  PATHWAY")):
                # Fix-R18E-1: in a KEGG drug flat file, PATHWAY is nested
                # 2 spaces under TARGET (not a top-level 0-indent field
                # like every other field this parser recognizes) --
                # confirmed live via raw curl for D01441 (imatinib), whose
                # 3 real pathways were silently dropped entirely, along
                # with their continuation lines (current_field was reset
                # to None on the unrecognized "  PATHWAY   ..." line, so
                # even the follow-on indented rows never attributed).
                # Content still starts at column 12 in both cases.
                current_field = "PATHWAY"
                parts = line[12:].strip().split("  ", 1)
                if len(parts) >= 2:
                    result["pathways"][parts[0].strip()] = parts[1].strip()
            elif line.startswith(("DISEASE", "  DISEASE")):
                # Fix-R18E-1: DISEASE is likewise nested 2 spaces under
                # EFFICACY in a KEGG drug flat file.
                current_field = "DISEASE"
                disease_line = line[12:].strip()
                if disease_line:
                    result["diseases"].append(disease_line)
            elif line.startswith("DBLINKS"):
                current_field = "DBLINKS"
                parts = line[12:].strip().split(": ", 1)
                if len(parts) == 2:
                    _store_dblink(result["dblinks"], parts[0], parts[1])
            elif line.startswith("EFFICACY"):
                current_field = "EFFICACY"
                result["efficacy"] = line[12:].strip()
            elif line.startswith("PRODUCT"):
                current_field = "PRODUCT"
                prod = line[12:].strip()
                if prod:
                    result["product"].append(prod)
            elif line.startswith("///"):
                break
            elif line.startswith("            "):
                content = line[12:].strip()
                if current_field == "NAME":
                    name = content.rstrip(";")
                    if name:
                        result["names"].append(name)
                elif current_field == "TARGET":
                    result["targets"].append(content)
                elif current_field == "PATHWAY":
                    parts = content.split("  ", 1)
                    if len(parts) >= 2:
                        result["pathways"][parts[0].strip()] = parts[1].strip()
                elif current_field == "DISEASE":
                    result["diseases"].append(content)
                elif current_field == "DBLINKS":
                    parts = content.split(": ", 1)
                    if len(parts) == 2:
                        _store_dblink(result["dblinks"], parts[0], parts[1])
                elif current_field == "EFFICACY":
                    result["efficacy"] = (result["efficacy"] or "") + " " + content
                elif current_field == "PRODUCT":
                    result["product"].append(content)
            else:
                current_field = None

        # The hand-written loop above captured only a subset of a KEGG drug
        # record. CLASS (therapeutic/chemical classification, e.g. "BCR-ABL
        # inhibitor"), REMARK (ATC code, therapeutic category, chemical
        # structure group), METABOLISM (the enzymes that metabolise the drug,
        # e.g. "CYP3A4 [HSA:1576]") and INTERACTION were dropped entirely --
        # core drug pharmacology for a tool named KEGG_get_drug. Surface them
        # from the generic field map, plus BRITE and a raw_fields / raw_data
        # catch-all so no further section can silently disappear (the same
        # guarantee the compound/module/reaction/enzyme parsers already give).
        raw = self._parse_kegg_record(text)
        result["drug_class"] = _section_lines(raw.get("CLASS"))
        result["remark"] = _section_lines(raw.get("REMARK"))
        result["atc_codes"] = _atc_codes(raw.get("REMARK"))
        result["metabolism"] = _section_lines(raw.get("METABOLISM"))
        result["interactions"] = _section_lines(raw.get("INTERACTION"))
        result["brite"] = raw.get("BRITE", [])
        result["raw_fields"] = raw
        result["raw_data"] = text

        return {
            "status": "success",
            "data": result,
            "metadata": {"source": "KEGG Drug", "drug_id": drug_id},
        }

    def _get_drug_targets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get gene targets linked to a KEGG drug."""
        drug_id = arguments.get("drug_id", "")
        if not drug_id:
            return {"status": "error", "error": "drug_id is required (e.g., 'D00109')"}

        # KEGG link: drug -> target genes
        url = f"{KEGG_BASE_URL}/link/hsa/{drug_id}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        targets = []
        for line in response.text.strip().split("\n"):
            if line.strip():
                parts = line.strip().split("\t")
                if len(parts) >= 2:
                    targets.append(parts[1])

        return {
            "status": "success",
            "data": {
                "drug_id": drug_id,
                "target_count": len(targets),
                "targets": targets,
            },
            "metadata": {"source": "KEGG Drug", "drug_id": drug_id},
        }

    # --- KEGG Network endpoints ---

    def _search_network(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search KEGG NETWORK database by keyword."""
        keyword = arguments.get("keyword", "")
        if not keyword:
            return {
                "status": "error",
                "error": "keyword is required (e.g., 'EGFR', 'RAS', 'p53')",
            }

        url = f"{KEGG_BASE_URL}/find/network/{keyword}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        networks = []
        for line in response.text.strip().split("\n"):
            if line.strip():
                parts = line.strip().split("\t", 1)
                if len(parts) >= 2:
                    net_id = parts[0].strip().replace("ne:", "")
                    networks.append({"network_id": net_id, "name": parts[1].strip()})

        max_results = arguments.get("max_results", 25)
        networks = networks[:max_results]

        return {
            "status": "success",
            "data": networks,
            "metadata": {
                "source": "KEGG Network",
                "keyword": keyword,
                "total": len(networks),
            },
        }

    def _get_network(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed KEGG network information."""
        network_id = arguments.get("network_id", "")
        if not network_id:
            return {
                "status": "error",
                "error": "network_id is required (e.g., 'N00001')",
            }

        # Fix-R18E-6: KEGG's REST API accepts a bare "N00001"-style
        # perturbed-network ID directly, but 404s on a bare "nt06276"-style
        # disease/map network ID -- it requires a "network:" prefix for
        # that ID family (confirmed live: GET /get/nt06276 -> 404, GET
        # /get/network:nt06276 -> 200). This nt###### format is exactly
        # what this same tool family's other outputs surface (e.g.
        # KEGG_get_disease's NETWORK field, KEGG_get_variant's networks
        # list), making it a natural, undocumented chaining trap.
        lookup_id = network_id
        if lookup_id.lower().startswith("nt") and ":" not in lookup_id:
            lookup_id = f"network:{lookup_id}"

        url = f"{KEGG_BASE_URL}/get/{lookup_id}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        text = response.text
        if not text.strip():
            return {"status": "error", "error": f"Network not found: {network_id}"}

        result = {
            "network_id": network_id,
            "name": None,
            "definition": None,
            "expanded": None,
            "classes": [],
            "diseases": [],
            "drugs": [],
            "elements": [],
            "genes": [],
            "pathways": [],
        }

        gene_lines: list = []
        pathway_lines: list = []
        current_field = None
        for line in text.split("\n"):
            if line.startswith("NAME"):
                result["name"] = line[12:].strip()
                current_field = None
            elif line.startswith("DEFINITION"):
                current_field = "DEFINITION"
                result["definition"] = line[12:].strip()
            elif line.startswith("  EXPANDED"):
                result["expanded"] = line[12:].strip()
                current_field = None
            elif line.startswith("CLASS"):
                current_field = "CLASS"
                result["classes"].append(line[12:].strip())
            elif line.startswith("DISEASE"):
                current_field = "DISEASE"
                result["diseases"].append(line[12:].strip())
            elif line.startswith("DRUG_TARGET") or line.startswith("DRUG"):
                current_field = "DRUG"
                drug_line = line[12:].strip()
                if drug_line:
                    result["drugs"].append(drug_line)
            elif line.startswith(("ELEMENT", "MEMBER")):
                # Fix-R18E-7: KEGG's Map-type network entries (nt######
                # IDs) list their child networks under MEMBER, not ELEMENT
                # (that field name is only used by N#####-style perturbed
                # networks) -- confirmed live for nt06276, whose 9 real
                # MEMBER entries were silently dropped entirely. Both
                # represent the same concept (child network elements) so
                # they're merged into the one "elements" output field.
                current_field = "ELEMENT"
                result["elements"].append(line[12:].strip())
            elif line.startswith("GENE"):
                # N#####-style perturbed-network records (e.g. N00151) list
                # the genes driving the network here as "<entrez_id>  <SYMBOL>;
                # <description>" -- previously unhandled entirely, so the tool
                # returned an empty gene list for exactly the records where a
                # caller needs it most, forcing manual decoding of the numeric
                # Entrez IDs embedded in "expanded" instead.
                current_field = "GENE"
                gene_lines.append(line[12:].strip())
            elif line.startswith("PATHWAY"):
                current_field = "PATHWAY"
                pathway_lines.append(line[12:].strip())
            elif line.startswith("///"):
                break
            elif line.startswith("            "):
                content = line[12:].strip()
                if current_field == "CLASS":
                    result["classes"].append(content)
                elif current_field == "DISEASE":
                    result["diseases"].append(content)
                elif current_field == "DRUG":
                    result["drugs"].append(content)
                elif current_field == "ELEMENT":
                    result["elements"].append(content)
                elif current_field == "GENE":
                    gene_lines.append(content)
                elif current_field == "PATHWAY":
                    pathway_lines.append(content)
                elif current_field == "DEFINITION":
                    result["definition"] = (result["definition"] or "") + " " + content
            else:
                current_field = None

        for gene_line in gene_lines:
            entrez_id, _, rest = gene_line.partition("  ")
            entrez_id = entrez_id.strip()
            symbol, _, description = rest.strip().partition(";")
            if entrez_id:
                result["genes"].append(
                    {
                        "entrez_id": entrez_id,
                        "symbol": symbol.strip(),
                        "description": description.strip(),
                    }
                )

        result["pathways"] = [
            {"pathway_id": pid, "name": name}
            for pid, name in self._parse_id_map(pathway_lines).items()
        ]

        # TYPE ("Reference" / "Variant" / the Map-class kind) and the literature
        # REFERENCE block were dropped by the loop above. TYPE in particular
        # tells a caller which network family an id belongs to. Surface them
        # from the generic field map, with raw_fields / raw_data as a
        # completeness catch-all.
        raw = self._parse_kegg_record(text)
        type_lines = _section_lines(raw.get("TYPE"))
        result["type"] = type_lines[0].strip() if type_lines else None
        result["references"] = _section_lines(raw.get("REFERENCE"))
        result["raw_fields"] = raw
        result["raw_data"] = text

        return {
            "status": "success",
            "data": result,
            "metadata": {"source": "KEGG Network", "network_id": network_id},
        }

    # --- KEGG Variant endpoints ---

    def _search_variant(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search KEGG VARIANT database by gene name."""
        keyword = arguments.get("keyword", "")
        if not keyword:
            return {
                "status": "error",
                "error": "keyword is required (e.g., 'BRAF', 'TP53', 'EGFR')",
            }

        url = f"{KEGG_BASE_URL}/find/variant/{keyword}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        variants = []
        for line in response.text.strip().split("\n"):
            if line.strip():
                parts = line.strip().split("\t", 1)
                if len(parts) >= 2:
                    var_id = parts[0].strip().replace("hsa_var:", "")
                    variants.append(
                        {"variant_id": var_id, "description": parts[1].strip()}
                    )

        max_results = arguments.get("max_results", 25)
        variants = variants[:max_results]

        return {
            "status": "success",
            "data": variants,
            "metadata": {
                "source": "KEGG Variant",
                "keyword": keyword,
                "total": len(variants),
            },
        }

    def _get_variant(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed KEGG variant information."""
        variant_id = arguments.get("variant_id", "")
        if not variant_id:
            return {
                "status": "error",
                "error": "variant_id is required (e.g., 'hsa_var:673v1' for BRAF V600E)",
            }

        # Ensure proper KEGG format
        if not variant_id.startswith("hsa_var:"):
            variant_id = f"hsa_var:{variant_id}"

        url = f"{KEGG_BASE_URL}/get/{variant_id}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        text = response.text
        if not text.strip():
            return {"status": "error", "error": f"Variant not found: {variant_id}"}

        result = {
            "variant_id": variant_id,
            "name": None,
            "type": None,
            "gene": None,
            "organism": None,
            "variations": [],
            "networks": [],
            "diseases": [],
            "drugs": [],
        }

        current_field = None
        current_variation = None
        for line in text.split("\n"):
            if line.startswith("NAME"):
                result["name"] = line[12:].strip()
                current_field = None
            elif line.startswith("TYPE"):
                result["type"] = line[12:].strip()
                current_field = None
            elif line.startswith("GENE"):
                result["gene"] = line[12:].strip()
                current_field = None
            elif line.startswith("ORGANISM"):
                result["organism"] = line[12:].strip()
                current_field = None
            elif line.startswith("VARIATION"):
                current_field = "VARIATION"
                content = line[12:].strip()
                current_variation = _new_kegg_variation(content)
                result["variations"].append(current_variation)
            elif line.startswith("NETWORK"):
                current_field = "NETWORK"
                result["networks"].append(line[12:].strip())
            elif line.startswith("DISEASE"):
                current_field = "DISEASE"
                result["diseases"].append(line[12:].strip())
            elif line.startswith("DRUG_TARGET"):
                current_field = "DRUG"
                result["drugs"].append(line[12:].strip())
            elif line.startswith("///"):
                break
            elif line.startswith("            "):
                content = line[12:].strip()
                if current_field == "VARIATION" and current_variation:
                    if content.startswith("mutation "):
                        current_variation = _new_kegg_variation(
                            content.replace("mutation ", "")
                        )
                        result["variations"].append(current_variation)
                    else:
                        # Capture any recognized cross-reference line (ClinVar,
                        # dbSNP, COSM, and -- per Fix-R18E-5 -- COSF/OmimVar)
                        # into its result field; unrecognized lines are ignored.
                        for prefix, key in _VARIANT_XREF_FIELDS.items():
                            if content.startswith(prefix):
                                current_variation[key] = content.replace(
                                    f"{prefix} ", ""
                                ).split()
                                break
                elif current_field == "NETWORK":
                    result["networks"].append(content)
                elif current_field == "DISEASE":
                    result["diseases"].append(content)
                elif current_field == "DRUG":
                    result["drugs"].append(content)
            else:
                current_field = None

        # The literature REFERENCE block was dropped by the loop above (25
        # references on hsa_var:673v1). Surface it from the generic field map,
        # with raw_fields / raw_data as a completeness catch-all.
        raw = self._parse_kegg_record(text)
        result["references"] = _section_lines(raw.get("REFERENCE"))
        result["raw_fields"] = raw
        result["raw_data"] = text

        return {
            "status": "success",
            "data": result,
            "metadata": {"source": "KEGG Variant", "variant_id": variant_id},
        }

    @staticmethod
    def _parse_kegg_record(text: str) -> Dict[str, list]:
        """Parse a KEGG flat-file record into {FIELD: [lines]}.

        KEGG records use a 12-char-wide field column; continuation lines are
        indented with 12 spaces. Returns a dict mapping each top-level field
        name to the list of its (de-indented) content lines, preserving order.
        """
        fields: Dict[str, list] = {}
        current = None
        for line in text.split("\n"):
            if line.startswith("///"):
                break
            if not line.strip():
                continue
            if line.startswith(" "):
                content = line[12:].rstrip() if len(line) > 12 else line.strip()
                if current is not None:
                    fields.setdefault(current, []).append(content)
            else:
                name = line[:12].strip()
                content = line[12:].rstrip() if len(line) > 12 else ""
                current = name
                fields.setdefault(current, []).append(content)
        return fields

    @staticmethod
    def _parse_id_map(lines: list) -> Dict[str, str]:
        """Parse KEGG ``"ID  description"`` two-column lines into {id: description}.

        Used for fields like PATHWAY/MODULE/ORTHOLOGY where each line is an entry
        ID followed by a double-space and a human-readable label.
        """
        result: Dict[str, str] = {}
        for line in lines:
            parts = line.split("  ", 1)
            entry_id = parts[0].strip()
            if entry_id:
                result[entry_id] = parts[1].strip() if len(parts) > 1 else ""
        return result

    def _get_module(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a KEGG MODULE entry (reaction-step definition + members)."""
        module_id = (arguments.get("module_id") or arguments.get("id") or "").strip()
        if not module_id:
            return {
                "status": "error",
                "error": "module_id is required (e.g., 'M00001' for glycolysis EM pathway)",
            }
        module_id = module_id.replace("md:", "")
        if not module_id.upper().startswith("M"):
            module_id = f"M{module_id}"

        url = f"{KEGG_BASE_URL}/get/{module_id}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)
        text = response.text
        if not text.strip():
            return {"status": "error", "error": f"Module not found: {module_id}"}

        fields = self._parse_kegg_record(text)
        name = " ".join(fields.get("NAME", [])).strip()
        definition = " ".join(fields.get("DEFINITION", [])).strip()
        module_class = " ".join(fields.get("CLASS", [])).strip()

        reactions = []
        for line in fields.get("REACTION", []):
            parts = line.split("  ", 1)
            rid = parts[0].strip()
            equation = parts[1].strip() if len(parts) > 1 else ""
            if rid:
                reactions.append({"reaction_id": rid, "definition": equation})

        compounds = []
        for line in fields.get("COMPOUND", []):
            parts = line.split("  ", 1)
            cid = parts[0].strip()
            cname = parts[1].strip() if len(parts) > 1 else ""
            if cid:
                compounds.append({"compound_id": cid, "name": cname})

        orthologs = []
        for line in fields.get("ORTHOLOGY", []):
            if line.strip():
                orthologs.append(line.strip())

        pathways = self._parse_id_map(fields.get("PATHWAY", []))

        return {
            "status": "success",
            "data": {
                "module_id": module_id,
                "name": name,
                "definition": definition,
                "class": module_class,
                "reactions": reactions,
                "compounds": compounds,
                "orthology": orthologs,
                "pathways": pathways,
                "raw_fields": fields,
                "raw_data": text,
            },
            "metadata": {"source": "KEGG MODULE", "module_id": module_id},
        }

    def _get_reaction(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a KEGG REACTION entry (balanced equation, EC, RCLASS, pathways)."""
        reaction_id = (
            arguments.get("reaction_id") or arguments.get("id") or ""
        ).strip()
        if not reaction_id:
            return {
                "status": "error",
                "error": "reaction_id is required (e.g., 'R00200' for pyruvate kinase)",
            }
        reaction_id = reaction_id.replace("rn:", "")
        if not reaction_id.upper().startswith("R"):
            reaction_id = f"R{reaction_id}"

        url = f"{KEGG_BASE_URL}/get/rn:{reaction_id}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)
        text = response.text
        if not text.strip():
            return {"status": "error", "error": f"Reaction not found: {reaction_id}"}

        fields = self._parse_kegg_record(text)
        name = " ".join(fields.get("NAME", [])).strip()
        definition = " ".join(fields.get("DEFINITION", [])).strip()
        equation = " ".join(fields.get("EQUATION", [])).strip()

        enzymes = []
        for line in fields.get("ENZYME", []):
            enzymes.extend(line.split())

        rclass = []
        for line in fields.get("RCLASS", []):
            if line.strip():
                rclass.append(line.strip())

        pathways = self._parse_id_map(fields.get("PATHWAY", []))
        modules = self._parse_id_map(fields.get("MODULE", []))

        return {
            "status": "success",
            "data": {
                "reaction_id": reaction_id,
                "name": name,
                "definition": definition,
                "equation": equation,
                "enzymes": enzymes,
                "rclass": rclass,
                "pathways": pathways,
                "modules": modules,
                "raw_fields": fields,
                "raw_data": text,
            },
            "metadata": {"source": "KEGG REACTION", "reaction_id": reaction_id},
        }

    def _get_enzyme(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a KEGG ENZYME (EC number) entry: names, EC class, reaction, orthologs."""
        ec_number = (
            arguments.get("ec_number")
            or arguments.get("enzyme_id")
            or arguments.get("id")
            or ""
        ).strip()
        if not ec_number:
            return {
                "status": "error",
                "error": "ec_number is required (e.g., '2.7.1.1' for hexokinase)",
            }
        ec_number = ec_number.replace("ec:", "").replace("EC ", "").strip()

        url = f"{KEGG_BASE_URL}/get/ec:{ec_number}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)
        text = response.text
        if not text.strip():
            return {"status": "error", "error": f"Enzyme not found: {ec_number}"}

        fields = self._parse_kegg_record(text)

        names = []
        for line in fields.get("NAME", []):
            nm = line.strip().rstrip(";")
            if nm:
                names.append(nm)

        ec_class = [
            line.strip().rstrip(";") for line in fields.get("CLASS", []) if line.strip()
        ]
        sysname = " ".join(fields.get("SYSNAME", [])).strip()
        reaction = " ".join(fields.get("REACTION", [])).strip()

        substrates = [
            line.strip().rstrip(";")
            for line in fields.get("SUBSTRATE", [])
            if line.strip()
        ]
        products = [
            line.strip().rstrip(";")
            for line in fields.get("PRODUCT", [])
            if line.strip()
        ]

        orthology = self._parse_id_map(fields.get("ORTHOLOGY", []))

        return {
            "status": "success",
            "data": {
                "ec_number": ec_number,
                "names": names,
                "class": ec_class,
                "sysname": sysname,
                "reaction": reaction,
                "substrates": substrates,
                "products": products,
                "orthology": orthology,
                "raw_fields": fields,
                "raw_data": text,
            },
            "metadata": {"source": "KEGG ENZYME", "ec_number": ec_number},
        }

    def _conv_ids(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Convert between KEGG identifiers and external database IDs.

        The KEGG /conv endpoint maps KEGG gene IDs to/from external databases:
        ncbi-geneid, ncbi-proteinid, uniprot, chebi, pubchem.
        """
        kegg_id = arguments.get("kegg_id", "")
        target_db = arguments.get("target_db", "")
        if not kegg_id:
            return {
                "status": "error",
                "error": "kegg_id is required (e.g., 'hsa:7157' for TP53)",
            }
        if not target_db:
            return {
                "status": "error",
                "error": "target_db is required: uniprot, ncbi-geneid, ncbi-proteinid, chebi, or pubchem",
            }

        valid_dbs = {"uniprot", "ncbi-geneid", "ncbi-proteinid", "chebi", "pubchem"}
        if target_db not in valid_dbs:
            return {
                "status": "error",
                "error": f"target_db must be one of: {', '.join(sorted(valid_dbs))}",
            }

        url = f"{KEGG_BASE_URL}/conv/{target_db}/{kegg_id}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        text = response.text.strip()
        if not text:
            return {
                "status": "error",
                "error": f"No {target_db} mapping found for {kegg_id}",
            }

        mappings = []
        for line in text.split("\n"):
            parts = line.strip().split("\t")
            if len(parts) == 2:
                mappings.append({"kegg_id": parts[0], "external_id": parts[1]})

        return {
            "status": "success",
            "data": mappings,
            "metadata": {
                "source": "KEGG conv",
                "query_kegg_id": kegg_id,
                "target_db": target_db,
                "total": len(mappings),
            },
        }

    def _link_entries(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Find cross-references between KEGG databases.

        The KEGG /link endpoint finds entries linked between databases,
        e.g., all pathways linked to a given gene, or all drugs for a disease.
        """
        # Normalize parameter aliases
        source = arguments.get("source") or arguments.get("entry_id") or ""
        target = arguments.get("target") or arguments.get("target_db") or ""
        if not source or not target:
            return {
                "status": "error",
                "error": "Both source and target are required. "
                "source: KEGG entry ID (e.g., 'hsa:7157'). "
                "target: KEGG database name (e.g., 'pathway', 'disease', 'drug'). "
                "Note: 'gene' is not a valid target — use organism codes like 'hsa' for human genes.",
            }

        # 'gene' is not a valid KEGG database for /link endpoint
        if target.lower() == "gene":
            return {
                "status": "error",
                "error": "target='gene' is not valid for KEGG /link. "
                "Use an organism-specific database code instead, e.g., 'hsa' for human, 'mmu' for mouse. "
                "Valid targets include: pathway, disease, drug, compound, hsa, mmu.",
            }

        url = f"{KEGG_BASE_URL}/link/{target}/{source}"
        response = requests.get(url, timeout=self.timeout)
        _require_data(response)

        text = response.text.strip()
        if not text:
            return {
                "status": "error",
                "error": f"No {target} entries linked to {source}",
            }

        links = []
        for line in text.split("\n"):
            parts = line.strip().split("\t")
            if len(parts) == 2:
                links.append({"source_id": parts[0], "target_id": parts[1]})

        return {
            "status": "success",
            "data": links,
            "metadata": {
                "source_query": source,
                "target_db": target,
                "total": len(links),
                "source": "KEGG link",
            },
        }
