"""
dbSNP REST API Tool

This tool provides access to the dbSNP (Single Nucleotide Polymorphism) database
for variant information, allele frequencies, and genomic coordinates.
"""

from typing import Dict, Any, Optional
from .exact_match import NotOneRecord, the_one_named
from .ncbi_eutils_tool import NCBIEUtilsTool
from .tool_registry import register_tool


def _merge_disclosure(queried: str, variant_data: Dict[str, Any]) -> Dict[str, Any]:
    """State that a queried rsID has been MERGED into another refSNP.

    dbSNP retires an rsID by merging it into the refSNP it duplicates, and
    esummary answers the retired id with the surviving record: confirmed live
    that uid 1982073 comes back with ``snp_id`` 1800470 and ``merged_sort``
    '1', while uid 429358 comes back with ``snp_id`` 429358 and
    ``merged_sort`` '0'. The wrapper built ``refsnp_id`` from the INPUT rather
    than from the record, so rs1982073 (TGFB1 L10P) was answered with
    ``refsnp_id`` "rs1982073" sitting beside ``snp_id`` 1800470 -- two identity
    fields disagreeing, with nothing saying why, and the retired id presented
    as the record's own. The variant is the right one, so this is an
    undisclosed rename rather than a wrong record; it still has to be said,
    because the caller is otherwise left quoting an obsolete identifier.
    """
    own = variant_data.get("snp_id")
    merged = str(variant_data.get("merged_sort") or "").strip() not in ("", "0")
    current = f"rs{own}" if own not in (None, "") else None
    if not merged and (current is None or current == queried):
        return {"refsnp_id": current or queried, "merged": False}
    return {
        # The record's OWN id, which is what the caller should go on quoting.
        "refsnp_id": current or queried,
        "queried_rsid": queried,
        "merged": True,
        "merged_into": current,
        "merge_note": (
            f"{queried} is a retired dbSNP identifier that has been merged into "
            f"{current}, and this answer is {current}'s record. The two name the "
            f"same variant; cite {current}."
        ),
    }


class dbSNPRESTTool(NCBIEUtilsTool):
    """Base class for dbSNP REST API tools with rate limiting."""

    def _current_gene_symbol(self, gene: str) -> Optional[str]:
        """``gene``'s current official symbol per NCBI's own gene database.

        dbSNP's ``[gene]`` index carries only the current HGNC symbol, so a
        retired one matches nothing -- confirmed live that "MLL[gene]" returns
        count 0 while "KMT2A[gene]" returns 39,863. NCBI's gene database does
        track the retired spelling as an alias (MLL -> gene id 4297, official
        symbol KMT2A, otheraliases "... HRX, HTRX, HTRX1, MLL, MLL1 ..."), so
        the rename is resolvable rather than guessable. Mirrors
        ``ClinVarSearchVariants._resolve_deprecated_gene_symbol``.

        Best-effort: None on any failure or when no human gene carries the
        symbol. Raises ``NotOneRecord`` when it is an alias of several genes.
        """
        try:
            found = self._make_request(
                "/esearch.fcgi",
                {
                    "db": "gene",
                    "term": f"{gene}[sym] AND human[orgn]",
                    "retmode": "json",
                },
            )
            if found.get("status") != "success":
                return None
            ids = found.get("data", {}).get("esearchresult", {}).get("idlist", [])
            if not ids:
                return None
            summary = self._make_request(
                "/esummary.fcgi",
                {"db": "gene", "id": ",".join(ids), "retmode": "json"},
            )
            if summary.get("status") != "success":
                return None
            records = summary.get("data", {}).get("result", {})
            genes = [records[i] for i in ids if records.get(i, {}).get("name")]
        except Exception:
            return None
        if len(genes) < 2:
            return genes[0]["name"] if genes else None
        record, _ = the_one_named(
            gene,
            genes,
            (
                lambda g: [g["name"]],
                lambda g: str(g.get("otheraliases") or "").split(", "),
            ),
            id_of=lambda g: g["name"],
            describe=lambda g: f"{g['name']} ({g.get('description')})",
            what="human genes",
            pass_instead="Pass the current symbol of the one you mean.",
        )
        return record["name"]


@register_tool("dbSNPGetVariantByRsID")
class dbSNPGetVariantByRsID(dbSNPRESTTool):
    """Get variant information by rsID."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint = "/esummary.fcgi"

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get variant by rsID using E-utilities."""
        rsid = arguments.get("rsid", "")
        if not rsid:
            return {"status": "error", "error": "rsid is required"}

        # Remove 'rs' prefix if present
        if rsid.startswith("rs"):
            rsid = rsid[2:]

        params = {"db": "snp", "id": rsid, "retmode": "json"}

        result = self._make_request(self.endpoint, params)

        # Parse and extract useful data from NCBI response
        if result.get("status") == "success":
            data = result.get("data", {})
            if isinstance(data, dict) and "result" in data:
                result_data = data["result"]
                variant_data = result_data.get(rsid)
                # Fix-R14E-1: NCBI's esummary.fcgi doesn't 404 or omit the ID
                # for a nonexistent rsID -- it returns a per-ID entry shaped
                # {"uid": "...", "error": "cannot get document summary"}
                # (confirmed live). The old check only tested key presence,
                # so this error-shaped entry was treated as a real record and
                # every field below silently defaulted to null/empty,
                # returning status:"success" for a variant that doesn't
                # exist. `.get()` already makes the isinstance check below
                # False for a missing key (returns None), so no separate
                # membership check is needed.
                if isinstance(variant_data, dict) and "error" not in variant_data:
                    # Extract key information
                    merge = _merge_disclosure(f"rs{rsid}", variant_data)
                    parsed_data = {
                        # Built from the RECORD, not from the input: see
                        # _merge_disclosure. A retired rsID is answered with
                        # the refSNP it was merged into, and saying so is the
                        # difference between citing a live identifier and an
                        # obsolete one.
                        **merge,
                        "snp_id": variant_data.get("snp_id"),
                        "chromosome": variant_data.get("chr"),
                        # esummary's `chrpos` is the coordinate on dbSNP's
                        # CURRENT assembly (GRCh38) and `chrpos_prev_assm` the
                        # one on the PREVIOUS assembly (GRCh37); confirmed live
                        # for rs429358, whose chrpos 19:44908684 is the textbook
                        # GRCh38 APOE coordinate and whose chrpos_prev_assm
                        # 19:45411941 is the textbook GRCh37 one. `position` was
                        # historically emitted unlabelled, with the GRCh37
                        # coordinate dropped entirely -- for rs80338939 the two
                        # differ by ~574 kb, so a GRCh37 pipeline could not tell
                        # which build it had received. `position` keeps its
                        # original value and type; the assembly label and the
                        # explicitly-named coordinates below are additive.
                        "position": variant_data.get("chrpos"),
                        "assembly": "GRCh38",
                        "position_grch38": variant_data.get("chrpos"),
                        "position_grch37": variant_data.get("chrpos_prev_assm"),
                        "allele": variant_data.get("allele"),
                        "snp_class": variant_data.get("snp_class"),
                        "clinical_significance": variant_data.get(
                            "clinical_significance", ""
                        ).split(","),
                        "genes": [
                            gene.get("name") for gene in variant_data.get("genes", [])
                        ],
                        "allele_frequencies": variant_data.get("global_mafs", []),
                        "hgvs_notation": variant_data.get("docsum", ""),
                        "spdi_notation": variant_data.get("spdi", ""),
                        "function_class": variant_data.get("fxn_class", "").split(","),
                        "validated": variant_data.get("validated", "").split(","),
                        "created_date": variant_data.get("createdate"),
                        "updated_date": variant_data.get("updatedate"),
                    }

                    result["data"] = parsed_data
                    result["rsid"] = parsed_data["refsnp_id"]
                else:
                    result["status"] = "error"
                    result["error"] = f"Variant rs{rsid} not found in dbSNP"
            else:
                result["status"] = "error"
                result["error"] = "Invalid response format from NCBI E-utilities"

        return result


@register_tool("dbSNPSearchByGene")
class dbSNPSearchByGene(dbSNPRESTTool):
    """Search variants by gene symbol."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint = "/esearch.fcgi"

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search variants by gene using E-utilities."""
        gene_symbol = arguments.get("gene_symbol", "")
        if not gene_symbol:
            return {"status": "error", "error": "gene_symbol is required"}

        limit = arguments.get("limit", 20)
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

        params = {
            "db": "snp",
            "term": f"{gene_symbol}[gene]",
            "retmode": "json",
            "retmax": limit,
            "retstart": offset,
        }

        result = self._make_request(self.endpoint, params)

        # Fix: a symbol dbSNP's [gene] index does not carry matched nothing and
        # came back as a plain `success` with total_count 0 -- confirmed live
        # that "MLL" (the retired symbol for KMT2A) and the invented
        # "ZZZFAKEGENE" BOTH returned 0, while "KMT2A" returns 39,863. "This
        # gene has no dbSNP variants" (never true of a real gene), "that symbol
        # is retired" and "that symbol does not exist" were one answer. NCBI
        # itself distinguishes the first from the other two -- the reply carries
        # errorlist {'phrasesnotfound': ['MLL[gene]']} and warninglist
        # outputmessages ['No items found.'] -- and its gene database resolves
        # the retired spelling (MLL -> gene id 4297, official symbol KMT2A), so
        # the rename is recovered rather than guessed. Mirrors the ClinVar
        # search's own deprecated-symbol handling (#1242).
        substituted_gene = None
        unindexed = False
        if result.get("status") == "success":
            esearch = (result.get("data") or {}).get("esearchresult") or {}
            phrases = (esearch.get("errorlist") or {}).get("phrasesnotfound") or []
            unindexed = bool(phrases) or int(esearch.get("count", 0) or 0) == 0
            if unindexed:
                try:
                    resolved = self._current_gene_symbol(gene_symbol)
                except NotOneRecord as error:
                    return {"status": "error", "error": str(error)}
                if resolved and resolved.upper() != gene_symbol.upper():
                    retry = self._make_request(
                        self.endpoint, dict(params, term=f"{resolved}[gene]")
                    )
                    retry_count = int(
                        ((retry.get("data") or {}).get("esearchresult") or {}).get(
                            "count", 0
                        )
                        or 0
                    )
                    if retry.get("status") == "success" and retry_count > 0:
                        result = retry
                        substituted_gene = resolved

        # Parse and extract useful data from NCBI response
        if result.get("status") == "success":
            data = result.get("data", {})
            if isinstance(data, dict) and "esearchresult" in data:
                esearch_data = data["esearchresult"]

                # Extract variant IDs
                variant_ids = esearch_data.get("idlist", [])
                count = int(esearch_data.get("count", 0))

                # Create variant list with basic info
                variants = []
                for variant_id in variant_ids:
                    variants.append(
                        {"refsnp_id": f"rs{variant_id}", "snp_id": int(variant_id)}
                    )

                parsed_data = {
                    "variants": variants,
                    "total_count": count,
                    "returned_count": len(variants),
                    "offset": offset,
                    "limit": limit,
                    "has_more": offset + len(variants) < count,
                    "next_offset": (
                        offset + len(variants)
                        if variants and offset + len(variants) < count
                        else None
                    ),
                    "truncated": offset + len(variants) < count,
                }

                if substituted_gene is not None:
                    # The rows below belong to the current symbol, not to the
                    # one the caller typed, so say so beside them rather than
                    # letting them pass as the requested symbol's variants.
                    parsed_data["resolved_gene_symbol"] = substituted_gene
                    parsed_data["gene_symbol_note"] = (
                        f"'{gene_symbol}' is not in dbSNP's current [gene] index; "
                        f"NCBI's gene database resolves it as a previous symbol for "
                        f"'{substituted_gene}', and the variants below are "
                        f"'{substituted_gene}'s."
                    )
                elif count == 0:
                    # Nothing matched and nothing resolved it, so name which of
                    # the two remaining cases this is instead of leaving a bare 0.
                    parsed_data["zero_result_hint"] = (
                        f"dbSNP's [gene] index does not carry '{gene_symbol}' and "
                        "NCBI's gene database has no human gene under that symbol "
                        "either, so this empty result is attributable to the symbol "
                        "rather than to an absence of variants: a real gene always "
                        "has dbSNP records. Verify the symbol (e.g. with "
                        "HGNC_search_genes or NCBIGene_search) -- a protein name "
                        "('dystrophin' for DMD) or a non-human symbol matches "
                        "nothing here."
                    )

                result["data"] = parsed_data
                result["gene_symbol"] = gene_symbol
            else:
                result["status"] = "error"
                result["error"] = "Invalid response format from NCBI E-utilities"

        return result


@register_tool("dbSNPGetFrequencies")
class dbSNPGetFrequencies(dbSNPRESTTool):
    """Get allele frequencies for a variant."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint = "/esummary.fcgi"

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get allele frequencies by rsID using E-utilities."""
        rsid = arguments.get("rsid", "")
        if not rsid:
            return {"status": "error", "error": "rsid is required"}

        # Remove 'rs' prefix if present
        if rsid.startswith("rs"):
            rsid = rsid[2:]

        params = {"db": "snp", "id": rsid, "retmode": "json"}

        result = self._make_request(self.endpoint, params)

        # Parse and extract frequency data from NCBI response
        if result.get("status") == "success":
            data = result.get("data", {})
            if isinstance(data, dict) and "result" in data:
                result_data = data["result"]
                variant_data = result_data.get(rsid)
                # Fix-R14E-1: see dbSNPGetVariantByRsID.run() -- the same
                # error-shaped entry (no "error" key check) causes a
                # nonexistent rsID to silently return an empty-but-"success"
                # frequencies list here too.
                if isinstance(variant_data, dict) and "error" not in variant_data:
                    # Extract allele frequency data
                    frequencies = []
                    unparsed = []
                    global_mafs = variant_data.get("global_mafs", [])

                    for maf in global_mafs:
                        study = maf.get("study", "Unknown")
                        freq_str = maf.get("freq", "")

                        # Parse frequency string (e.g., "C=0.1505591/754").
                        # The `/N` token is the count of observed ALLELES
                        # (chromosomes) carrying `allele`, NOT a number of
                        # individuals. Verified arithmetically on two rsIDs:
                        # 1000 Genomes phase 3 is 2504 samples = 5008 alleles,
                        # and 0.1505591 x 5008 = 754 (rs429358) while
                        # 0.002396 x 5008 = 12 (rs80338939) -- multiplying by
                        # 2504 instead gives 377 and 6, matching neither token.
                        # TOPMED freeze 8 (132,345 samples = 264,690 alleles)
                        # confirms it independently: 0.1553138 x 264690 = 41110.
                        # Emitting this as `sample_count` understated study
                        # power by ~2x and, read as individuals, made a rare
                        # variant look like it rested on a dozen people rather
                        # than a dozen carrier chromosomes out of 5008.
                        if "=" in freq_str and "/" in freq_str:
                            try:
                                allele_part, count_part = freq_str.split("/")
                                allele = allele_part.split("=")[0]
                                frequency = float(allele_part.split("=")[1])
                                allele_count = int(count_part)

                                frequencies.append(
                                    {
                                        "study": study,
                                        "allele": allele,
                                        "frequency": frequency,
                                        # Correctly-named field.
                                        "allele_count": allele_count,
                                        # Legacy misnomer, retained verbatim
                                        # for backwards compatibility. Same
                                        # value as `allele_count`.
                                        "sample_count": allele_count,
                                    }
                                )
                            except (ValueError, IndexError):
                                unparsed.append({"study": study, "raw": freq_str})
                        else:
                            # A freq string without both "=" and "/" fell
                            # through the `if` with no else, so the study
                            # vanished and `total_studies` -- which counts the
                            # PARSED rows -- shrank to match. All 22 of
                            # rs429358's studies parse, so this is a latent
                            # drop rather than a measured one; it is reported
                            # instead of skipped, and the upstream count is
                            # now beside the parsed one so the two can be
                            # compared.
                            unparsed.append({"study": study, "raw": freq_str})

                    parsed_data = {
                        # The merge disclosure travels with the frequencies
                        # too: this path reported only the rsID the caller
                        # typed and no snp_id at all, so a retired identifier
                        # was completely invisible here -- rs1982073 returned
                        # 18 frequency rows under its own obsolete name.
                        **_merge_disclosure(f"rs{rsid}", variant_data),
                        "snp_id": variant_data.get("snp_id"),
                        "frequencies": frequencies,
                        "total_studies": len(frequencies),
                        "studies_reported": len(global_mafs),
                        "studies_parsed": len(frequencies),
                        "studies_unparsed": unparsed,
                        "all_studies_parsed": len(frequencies) == len(global_mafs),
                    }

                    result["data"] = parsed_data
                    result["rsid"] = parsed_data["refsnp_id"]
                else:
                    result["status"] = "error"
                    result["error"] = f"Variant rs{rsid} not found in dbSNP"
            else:
                result["status"] = "error"
                result["error"] = "Invalid response format from NCBI E-utilities"

        return result
