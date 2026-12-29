"""
NCBI Nucleotide Search Tool

This tool provides search capabilities for NCBI's Nucleotide database (GenBank/EMBL/RefSeq)
using E-utilities (esearch + efetch). Allows searching by organism name, gene name, keywords,
and retrieving accession numbers.
"""

import re
from typing import Dict, Any, Optional
from .ncbi_eutils_tool import NCBIEUtilsTool, esearch_query_disclosure
from .species_forms import ENTREZ, species_params
from .tool_registry import register_tool


# Friendly sort names -> NCBI nuccore sort schemas (verified against esearch).
_NCBI_SORT = {"pub_date": "Date Released", "length": "Sequence Length"}

# Residue letters in a sequence line. Position numbers, which flat-file
# formats put at the start (GenBank) or the end (EMBL) of every sequence
# line, are digits and are therefore excluded.
_RESIDUE_RE = re.compile(r"[A-Za-z*-]")

# Where the sequence block starts in each flat-file format, and where it ends.
_FLAT_FILE_SEQUENCE_START = {"gb": "ORIGIN", "gp": "ORIGIN", "embl": "SQ"}

# The rettype values efetch honours for db=nucleotide. Anything else -- 'embl',
# 'gp', or a typo -- is not refused: efetch answers HTTP 200 with the default
# GenBank flat file, which the wrapper then labelled with the format that was
# asked for. A caller who asked for EMBL got a GenBank record called EMBL.
# Verified live: rettype=embl, rettype=gp and rettype=notarealformat all
# return the same 'LOCUS NM_000546 ...' GenBank text.
_SUPPORTED_SEQUENCE_FORMATS = ("fasta", "gb")


def _unsupported_format_message(seq_format: str) -> str:
    """Say that NCBI will not honour this format, and where to get it."""
    message = (
        f"NCBI E-utilities does not serve '{seq_format}' for the nucleotide "
        "database: it answers such a request with a GenBank flat file instead "
        "of refusing it. Supported here: "
        f"{', '.join(_SUPPORTED_SEQUENCE_FORMATS)}."
    )
    if seq_format == "embl":
        message += (
            " For an EMBL flat file use ena_get_sequence_embl or "
            "ena_get_entry; they serve the ENA copy, which is held under the "
            "EMBL/GenBank accession (U00096) rather than the RefSeq one "
            "(NC_000913)."
        )
    elif seq_format == "gp":
        message += (
            " GenPept is a protein format; this tool reads the nucleotide "
            "database. Use NCBIProtein_get_summary or "
            "UniProt_get_entry_by_accession for a protein record."
        )
    return message


def record_sequence_length(text: str, seq_format: str) -> Optional[int]:
    """How many bases or residues the fetched record actually holds.

    ``len(record_text)`` is the size of the downloaded file, not the length
    of the sequence in it: a ten-base GenBank fetch of NM_000546 is 11,993
    characters of annotation around ten letters of sequence. Reported beside
    the sequence under the name ``length`` that was a number about nothing
    the caller had asked for. Returns None when the format is not one whose
    sequence block this can read.
    """
    if not text:
        return 0
    fmt = (seq_format or "fasta").lower()
    if fmt == "fasta":
        total = 0
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(">"):
                continue
            total += len(_RESIDUE_RE.findall(stripped))
        return total

    start_marker = _FLAT_FILE_SEQUENCE_START.get(fmt)
    if start_marker is None:
        return None

    total = 0
    in_block = False
    saw_block = False
    for line in text.splitlines():
        if not in_block:
            if line.startswith(start_marker):
                in_block = True
                saw_block = True
            continue
        if line.startswith("//"):
            in_block = False
            continue
        total += len(_RESIDUE_RE.findall(line))
    return total if saw_block else None


@register_tool("NCBINucleotideSearchTool")
class NCBINucleotideSearchTool(NCBIEUtilsTool):
    """
    NCBI Nucleotide Database Search Tool using E-utilities.
    Searches GenBank/EMBL/RefSeq for DNA/RNA sequences by organism, gene, keywords.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.db = "nucleotide"  # Database name for E-utilities

    @species_params(organism=ENTREZ)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the nucleotide search with given arguments."""
        operation = arguments.get("operation")
        # Auto-fill operation from tool config const if not provided by user
        if not operation:
            operation = self.get_schema_const_operation()

        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}

        if operation == "search":
            return self._search_nucleotide(arguments)
        elif operation == "fetch_accession":
            return self._fetch_accession(arguments)
        elif operation == "fetch_sequence":
            return self._fetch_sequence(arguments)
        else:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}",
            }

    def _build_search_term(self, arguments: Dict[str, Any]) -> str:
        """Build NCBI search term from arguments."""
        terms = []

        # Organism filter
        if arguments.get("organism"):
            terms.append(f"{arguments['organism']}[Organism]")

        # Gene name filter
        if arguments.get("gene"):
            terms.append(f"{arguments['gene']}[Gene]")

        # Strain filter
        if arguments.get("strain"):
            terms.append(f"{arguments['strain']}[Strain]")

        # Keywords/title search
        if arguments.get("keywords"):
            terms.append(f"{arguments['keywords']}[Title]")

        # Sequence type filter
        if arguments.get("seq_type"):
            seq_type = arguments["seq_type"]
            if seq_type == "complete_genome":
                terms.append("complete genome[Title]")
            elif seq_type == "mrna":
                terms.append("mRNA[Filter]")
            elif seq_type == "refseq":
                terms.append("RefSeq[Filter]")

        if arguments.get("query"):
            if not terms:
                return arguments["query"]
            terms.append(arguments["query"])

        # Combine terms with AND
        if terms:
            return " AND ".join(f"({term})" for term in terms)

        return arguments.get("query", "")

    def _search_nucleotide(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Search NCBI nucleotide database and return UIDs.
        Uses esearch to find matching records.
        """
        try:
            # Build search term
            search_term = self._build_search_term(arguments)

            if not search_term:
                return {
                    "status": "error",
                    "error": "No search criteria provided. Use organism, gene, keywords, or query.",
                }

            limit = arguments.get("limit")
            if limit is None:
                limit = arguments.get("max_results", 20)
            offset = arguments.get("offset", 0)
            if (
                isinstance(limit, bool)
                or not isinstance(limit, int)
                or not 1 <= limit <= 100
            ):
                return {
                    "status": "error",
                    "error": "limit must be an integer between 1 and 100",
                    "parameter": "limit",
                }
            if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
                return {
                    "status": "error",
                    "error": "offset must be a non-negative integer",
                    "parameter": "offset",
                }

            # Build esearch parameters
            params = {
                "db": self.db,
                "term": search_term,
                "retmode": "json",
                "retmax": limit,
                "retstart": offset,
            }
            # NCBI names its sort schemas differently ("Date Released", "Sequence
            # Length") and ignores unknown ones with a warning, so pub_date and
            # title used to have no effect. Relevance is esearch's default.
            sort = _NCBI_SORT.get(arguments.get("sort", "relevance"))
            if sort:
                params["sort"] = sort

            result = self._make_request("/esearch.fcgi", params)

            if result["status"] == "error":
                return result

            data = result.get("data", {})
            if isinstance(data, dict):
                esearch_result = data.get("esearchresult", {})
                uids = esearch_result.get("idlist", [])
                count = int(esearch_result.get("count", 0))
                returned = len(uids)
                has_more = offset + returned < count

                # Auto-fetch accession numbers so results are immediately usable
                accessions = []
                if uids:
                    try:
                        acc_result = self._make_request(
                            "/efetch.fcgi",
                            {
                                "db": self.db,
                                "id": ",".join(uids),
                                "rettype": "acc",
                                "retmode": "text",
                            },
                        )
                        if acc_result["status"] == "success":
                            raw = acc_result.get("data", "")
                            if isinstance(raw, str):
                                accessions = [
                                    a.strip()
                                    for a in raw.strip().split("\n")
                                    if a.strip()
                                ]
                    except Exception:
                        pass

                payload = {
                    "uids": uids,
                    "accessions": accessions,
                    "count": count,
                    "returned": returned,
                    "offset": offset,
                    "limit": limit,
                    "has_more": has_more,
                    "next_offset": offset + returned if returned and has_more else None,
                    "truncated": has_more,
                    "search_term": search_term,
                }
                # Fix-54A-1: ``search_term`` echoed back the term as SUBMITTED,
                # not the term nuccore ran. esearch drops phrases it cannot
                # match and answers the remainder, so this field asserted a
                # query that was not executed. Measured: term
                # "BRCA1 zzzqqqxyz nonexistentterm12345" returned count 66893
                # -- identical to "BRCA1" alone -- with both nonsense phrases
                # in errorlist.phrasesnotfound and nothing said about it.
                disclosure = esearch_query_disclosure(esearch_result, source="nuccore")
                if disclosure:
                    payload["query_disclosure"] = disclosure
                return {
                    "status": "success",
                    "data": payload,
                    "total_count": count,
                    "url": result.get("url"),
                }
            else:
                return {
                    "status": "error",
                    "error": "Unexpected response format from NCBI",
                }

        except Exception as e:
            return {"status": "error", "error": f"Search failed: {str(e)}"}

    def _fetch_accession(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Fetch accession numbers for given UIDs.
        Uses efetch with rettype=acc to get just accession numbers.
        """
        try:
            uids = arguments.get("uids", [])

            if isinstance(uids, str):
                uids = [uids]

            if not uids:
                return {"status": "error", "error": "Missing required parameter: uids"}

            # Build efetch parameters
            params = {
                "db": self.db,
                "id": ",".join(str(uid) for uid in uids),
                "rettype": "acc",
                "retmode": "text",
            }

            # Make request
            result = self._make_request("/efetch.fcgi", params)

            if result["status"] == "error":
                return result

            # Parse accession numbers from response
            data = result.get("data", "")
            if isinstance(data, str):
                accessions = [
                    acc.strip() for acc in data.strip().split("\n") if acc.strip()
                ]

                return {
                    "status": "success",
                    "data": accessions,
                    "count": len(accessions),
                    "url": result.get("url"),
                }
            else:
                return {
                    "status": "error",
                    "error": "Unexpected response format from NCBI",
                }

        except Exception as e:
            return {"status": "error", "error": f"Fetch accessions failed: {str(e)}"}

    def _fetch_sequence(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Fetch sequence data for given accession(s).
        Uses efetch to retrieve sequences in specified format.
        """
        try:
            accession = arguments.get("accession")

            if not accession:
                return {
                    "status": "error",
                    "error": "Missing required parameter: accession",
                }

            # Get format (default to fasta)
            seq_format = (arguments.get("format") or "fasta").lower()
            if seq_format not in _SUPPORTED_SEQUENCE_FORMATS:
                return {
                    "status": "error",
                    "error": _unsupported_format_message(seq_format),
                }

            # Build efetch parameters
            params = {
                "db": self.db,
                "id": accession,
                "rettype": seq_format,
                "retmode": "text",
            }

            start, stop = arguments.get("start"), arguments.get("stop")
            for name, position in (("start", start), ("stop", stop)):
                if position is not None and (
                    isinstance(position, bool)
                    or not isinstance(position, int)
                    or position < 1
                ):
                    return {
                        "status": "error",
                        "error": f"{name} must be a positive integer (1-based position)",
                    }
            if start and stop and start > stop:
                return {
                    "status": "error",
                    "error": "start must not be larger than stop; use strand='minus' "
                    "for the reverse complement",
                }
            region = {}
            if start:
                region["seq_start"] = start
            if stop:
                region["seq_stop"] = stop
            strand = arguments.get("strand") or "plus"
            if strand == "minus":
                region["strand"] = 2
            elif strand != "plus":
                return {
                    "status": "error",
                    "error": "strand must be 'plus' or 'minus'",
                }
            params.update(region)

            # Make request
            result = self._make_request("/efetch.fcgi", params)

            if result["status"] == "error":
                return result

            # Return sequence data
            data = result.get("data", "")

            sequence_length = record_sequence_length(data, seq_format)
            return {
                **({"region": region} if region else {}),
                "status": "success",
                "data": data,
                "accession": accession,
                "format": seq_format,
                # `length` used to be len(data), the size of the downloaded
                # record text, which for every format but bare FASTA is
                # mostly annotation: a 10-base GenBank fetch reported
                # length 11993. It now counts the sequence itself, and the
                # size of the text is reported under its own name.
                "length": sequence_length,
                "sequence_length": sequence_length,
                "record_characters": len(data),
                "url": result.get("url"),
            }

        except Exception as e:
            return {"status": "error", "error": f"Fetch sequence failed: {str(e)}"}
