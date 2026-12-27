"""
MARRVEL tools for ToolUniverse — aggregated human gene & disease data.

MARRVEL (Model organism Aggregated Resources for Rare Variant ExpLoration, BCM)
aggregates human gene/disease annotation from many sources (OMIM, HGNC, Ensembl,
Entrez, UniProt, Pharos) behind one API. These tools expose the human gene-level
endpoints used in rare-disease / Mendelian variant triage.

API: https://api.marrvel.org/data  (public, no authentication, JSON)
"""

import re
from typing import Any, Dict, List, Optional, Tuple

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

MARRVEL_BASE = "https://api.marrvel.org/data"
HUMAN_TAXON = "9606"

# Fix-R27A-3: MARRVEL indexes only *current* approved HGNC symbols. Asking it
# for a retired symbol or an alias returns HTTP 200 with an empty body -- `{}`
# from the gene endpoint and `null` from the omim endpoint (both confirmed
# live for 'RP20') -- which is byte-for-byte the same answer it gives for a
# symbol that does not exist at all. That collapses "you used the old name"
# into "no such gene", and old locus names (RP20 / LCA2 for RPE65) are exactly
# what turns up in the rare-disease triage workflows these tools advertise.
# HGNC's public keyless REST search resolves previous symbols and aliases to
# the current approved symbol, so an empty MARRVEL answer is re-checked there
# once and the lookup retried with the approved symbol.
HGNC_SEARCH_BASE = "https://rest.genenames.org/search"
# Deliberately short and independent of the tool's own timeout: this is a
# fallback on an already-empty answer and must not double worst-case latency.
HGNC_TIMEOUT = 8
# Only feed simple symbol-shaped tokens into the HGNC Solr query -- spaces,
# quotes or boolean operators from a caller would change the query's meaning.
_SYMBOL_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,30}$")


def _hgnc_lookup(symbol: str) -> Tuple[str, Optional[str], List[str]]:
    """Resolve a retired symbol/alias to its current approved HGNC symbol.

    Returns ``(outcome, resolved_symbol, candidates)`` where *outcome* is one
    of ``"resolved"`` (exactly one current symbol, different from *symbol*),
    ``"ambiguous"`` (the token is an alias of several genes -- never guess
    which one the caller meant), ``"none"`` (HGNC knows no such prev/alias
    symbol) or ``"unavailable"`` (HGNC could not be reached / parsed).

    Never raises: any HGNC problem degrades to ``"unavailable"`` so a working
    MARRVEL call is never turned into an error by this fallback.
    """
    if not _SYMBOL_SAFE.match(symbol):
        return "none", None, []
    url = f"{HGNC_SEARCH_BASE}/prev_symbol:{symbol}+OR+alias_symbol:{symbol}"
    try:
        resp = requests.get(
            url, headers={"Accept": "application/json"}, timeout=HGNC_TIMEOUT
        )
        if resp.status_code != 200:
            return "unavailable", None, []
        docs = (resp.json() or {}).get("response", {}).get("docs", []) or []
    except (requests.exceptions.RequestException, ValueError, AttributeError):
        return "unavailable", None, []

    candidates: List[str] = []
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        cand = (doc.get("symbol") or "").strip()
        if cand and cand not in candidates:
            candidates.append(cand)
    if not candidates:
        return "none", None, []
    if len(candidates) > 1:
        return "ambiguous", None, candidates
    if candidates[0].upper() == symbol.upper():
        # Same symbol back -- retrying would just repeat the empty answer.
        return "none", None, candidates
    return "resolved", candidates[0], candidates


def _not_found_note(symbol: str, outcome: str, candidates: List[str]) -> str:
    """Actionable note for an empty MARRVEL answer that stayed empty."""
    base = (
        f"No MARRVEL record for '{symbol}'. MARRVEL indexes only current "
        f"approved HGNC symbols."
    )
    if outcome == "ambiguous":
        return (
            f"{base} '{symbol}' is a previous symbol or alias of several genes "
            f"({', '.join(candidates)}); re-run with the intended one."
        )
    if outcome == "unavailable":
        return (
            f"{base} The HGNC previous-symbol/alias lookup used to check for a "
            f"renamed gene was unavailable, so '{symbol}' could not be checked "
            f"against retired symbols -- retry, or supply the current approved "
            f"symbol."
        )
    return (
        f"{base} HGNC's previous-symbol/alias search did not resolve '{symbol}' "
        f"to a current approved symbol -- check the spelling or supply the "
        f"current approved symbol."
    )


def _substitution_note(symbol: str, resolved: str) -> str:
    return (
        f"'{symbol}' has no MARRVEL record because it is not a current approved "
        f"HGNC symbol; HGNC resolves it to '{resolved}' (previous symbol or "
        f"alias). The data below is for '{resolved}', not for '{symbol}' as "
        f"typed."
    )


def _resolve_symbol(
    arguments: Dict[str, Any],
) -> Tuple[Optional[str], Optional[Dict[str, str]]]:
    # Fix-R32B-4: unlike most other gene-input tools in this codebase
    # (DGIdb, OpenTargets, ensembl_lookup_gene, ...), these tools only
    # accepted the bare "symbol" param with no gene/gene_symbol alias --
    # confirmed live that the natural-language guess {"gene_symbol":
    # "PTPN22"} failed schema validation entirely.
    supplied = []
    for name in ("symbol", "gene_symbol", "gene"):
        if name not in arguments or arguments[name] is None:
            continue
        value = arguments[name]
        if not isinstance(value, str) or not value.strip():
            return None, {
                "status": "error",
                "error": f"'{name}' must be a non-empty string",
            }
        supplied.append((name, value.strip()))
    if not supplied:
        return None, {
            "status": "error",
            "error": "'symbol' (or gene_symbol/gene alias) is required",
        }
    normalized = {value.upper() for _, value in supplied}
    if len(normalized) != 1:
        return None, {
            "status": "error",
            "error": "Conflicting gene symbols were supplied through aliases",
        }
    # MARRVEL's gene endpoint is case-sensitive and returns HTTP 200 with an
    # empty object for a lowercase HGNC symbol, so canonicalize before request.
    return next(iter(normalized)), None


@register_tool("MARRVELGeneTool")
class MARRVELGeneTool(BaseTool):
    """Aggregated identity/annotation for a human gene by symbol."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("fields", {}).get("timeout", 30)

    def _fetch(
        self, symbol: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Return ``(record_or_None, error_response_or_None)``.

        A 404 and an HTTP 200 with an empty body are the same user-visible
        situation ("MARRVEL has nothing under this symbol"), so both come back
        as ``(None, None)`` and share one not-found path.
        """
        url = f"{MARRVEL_BASE}/gene/taxonId/{HUMAN_TAXON}/symbol/{symbol}"
        try:
            resp = requests.get(
                url, headers={"Accept": "application/json"}, timeout=self.timeout
            )
            if resp.status_code == 404:
                return None, None
            resp.raise_for_status()
            rec = resp.json()
        except requests.exceptions.Timeout:
            return None, {
                "status": "error",
                "error": f"MARRVEL request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return None, {"status": "error", "error": f"MARRVEL request failed: {e}"}
        except ValueError:
            return None, {
                "status": "error",
                "error": "MARRVEL returned a non-JSON response",
            }
        if not isinstance(rec, dict) or not rec:
            return None, None
        return rec, None

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        symbol, argument_error = _resolve_symbol(arguments)
        if argument_error:
            return argument_error
        assert symbol is not None

        rec, err = self._fetch(symbol)
        if err:
            return err

        resolved: Optional[str] = None
        if rec is None:
            # Fix-R27A-3: empty answer -- ask HGNC once whether this is a
            # retired symbol/alias, and if so retry once with the current
            # approved symbol. At most one resolution, no recursion.
            outcome, candidate, candidates = _hgnc_lookup(symbol)
            if outcome == "resolved" and candidate:
                retried, retry_err = self._fetch(candidate)
                if retried is not None and not retry_err:
                    rec, resolved = retried, candidate
            if rec is None:
                return {
                    "status": "success",
                    "data": {},
                    "metadata": {
                        "total_results": 0,
                        "query_symbol": symbol,
                        "note": _not_found_note(symbol, outcome, candidates),
                        "transport_security": "unencrypted_http_upstream",
                    },
                }

        expected_symbol = resolved or symbol
        returned_symbol = rec.get("symbol")
        if (
            not isinstance(returned_symbol, str)
            or returned_symbol.upper() != expected_symbol.upper()
        ):
            return {
                "status": "error",
                "error": "MARRVEL returned a different gene than requested",
                "requested_symbol": expected_symbol,
                "returned_symbol": returned_symbol,
            }
        xref = rec.get("xref", {}) or {}
        if not isinstance(xref, dict):
            return {"status": "error", "error": "MARRVEL returned malformed xref data"}
        list_fields = (
            "alias",
            "prevSymbols",
            "pharosLigandsIds",
            "pharosLegandsIds",
            "pharosTargetIds",
        )
        if any(not isinstance(rec.get(field, []), list) for field in list_fields):
            return {
                "status": "error",
                "error": "MARRVEL returned a malformed list-valued gene field",
            }
        direct_hgnc = rec.get("hgncId")
        xref_hgnc = xref.get("hgncId")
        if (
            direct_hgnc is not None
            and xref_hgnc is not None
            and str(direct_hgnc) != str(xref_hgnc)
        ):
            return {
                "status": "error",
                "error": "MARRVEL returned conflicting HGNC identifiers",
                "direct_hgnc_id": direct_hgnc,
                "xref_hgnc_id": xref_hgnc,
            }
        pharos_ligands = rec.get("pharosLigandsIds", [])
        legacy_pharos_ligands = rec.get("pharosLegandsIds", [])
        if pharos_ligands and legacy_pharos_ligands != pharos_ligands:
            return {
                "status": "error",
                "error": "MARRVEL returned conflicting Pharos ligand ID fields",
            }
        metadata: Dict[str, Any] = {
            "total_results": 1,
            "query_symbol": symbol,
            "source": "MARRVEL (aggregated)",
            "returned_symbol_verified": True,
            "source_record_complete": True,
            "transport_security": "unencrypted_http_upstream",
        }
        if resolved:
            # Never silently answer about a different gene than the caller
            # typed -- name both symbols in the metadata.
            metadata["resolved_symbol"] = resolved
            metadata["resolved_note"] = _substitution_note(symbol, resolved)
        return {
            "status": "success",
            "data": {
                "symbol": returned_symbol,
                "name": rec.get("name"),
                "description": rec.get("description"),
                "entrez_id": rec.get("entrezId"),
                "hgnc_id": str(xref_hgnc or direct_hgnc)
                if (xref_hgnc is not None or direct_hgnc is not None)
                else None,
                # Fix-R78A-1: MARRVEL's own /gene/taxonId/.../symbol/... endpoint
                # returns a bogus small placeholder integer in xref.omimId (e.g.
                # "1" for BRCA1/EGFR/APOE/MYH7/TP53, "6" for CFTR/PTEN) instead
                # of the real 6-digit OMIM MIM number -- confirmed live across
                # multiple genes, so this isn't a per-gene data gap. The correct
                # gene_mim_number is only available from MARRVEL's dedicated OMIM
                # endpoint, exposed here as MARRVEL_get_omim_phenotypes -- point
                # callers there instead of surfacing this misleading value.
                "ensembl_id": xref.get("ensemblId"),
                "uniprot_id": rec.get("uniprotKBId"),
                "taxon_id": rec.get("taxonId"),
                "chromosome": rec.get("chr"),
                "location": rec.get("location"),
                "grch38_start": rec.get("grch38Start"),
                "grch38_stop": rec.get("grch38Stop"),
                "grch39_stop_upstream": rec.get("grch39Stop"),
                "hg19_chromosome": rec.get("hg19Chr"),
                "hg19_start": rec.get("hg19Start"),
                "hg19_stop": rec.get("hg19Stop"),
                "type": rec.get("type"),
                "aliases": rec.get("alias", []),
                "prev_symbols": rec.get("prevSymbols", []),
                "summary": rec.get("entrezSummary"),
                "status": rec.get("status"),
                "last_modified": rec.get("lastModified"),
                "pharos_ligand_ids": pharos_ligands or legacy_pharos_ligands,
                "pharos_target_ids": rec.get("pharosTargetIds", []),
            },
            "metadata": metadata,
        }


@register_tool("MARRVELOmimTool")
class MARRVELOmimTool(BaseTool):
    """OMIM phenotype/disease associations for a human gene by symbol."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("fields", {}).get("timeout", 30)

    def _fetch(
        self, symbol: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Return ``(parsed_record_or_None, error_response_or_None)``.

        This endpoint answers an unknown/retired symbol with HTTP 200 and a
        body of literal ``null`` (confirmed live for 'RP20'), i.e. the same
        user-visible situation as the gene endpoint's ``{}`` and as a 404 --
        all three come back as ``(None, None)``.
        """
        url = f"{MARRVEL_BASE}/omim/gene/symbol/{symbol}"
        try:
            resp = requests.get(
                url, headers={"Accept": "application/json"}, timeout=self.timeout
            )
            if resp.status_code == 404:
                return None, None
            resp.raise_for_status()
            payload = resp.json()
        except requests.exceptions.Timeout:
            return None, {
                "status": "error",
                "error": f"MARRVEL request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return None, {"status": "error", "error": f"MARRVEL request failed: {e}"}
        except ValueError:
            return None, {
                "status": "error",
                "error": "MARRVEL returned a non-JSON response",
            }

        if not payload:
            return None, None
        phenos = []
        record_metadata = {}
        allelic_variants = []
        if isinstance(payload, dict):
            phenos = payload.get("phenotypes", [])
            allelic_variants = payload.get("allelicVariants", [])
            if not isinstance(phenos, list) or not isinstance(allelic_variants, list):
                return None, {
                    "status": "error",
                    "error": "MARRVEL returned malformed OMIM phenotype or allelic-variant data",
                }
            record_metadata = {
                "gene_mim_number": payload.get("mimNumber"),
                "title": payload.get("title"),
                "description": payload.get("description"),
                "status": payload.get("status"),
                "last_update": payload.get("lastUpdate"),
            }
        elif isinstance(payload, list):
            phenos = payload
        else:
            return None, {
                "status": "error",
                "error": "MARRVEL returned an unexpected OMIM response shape",
            }
        if any(not isinstance(p, dict) for p in phenos):
            return None, {
                "status": "error",
                "error": "MARRVEL returned a malformed OMIM phenotype record",
            }
        results = []
        for phenotype in phenos:
            results.append(
                {
                    "gene_mim_number": phenotype.get("mimNumber"),
                    "phenotype": phenotype.get("phenotype"),
                    "phenotype_mim_number": phenotype.get("phenotypeMimNumber"),
                    "inheritance": phenotype.get("phenotypeInheritance"),
                    "phenotype_mapping_key": phenotype.get("phenotypeMappingKey"),
                    "phenotypic_series": phenotype.get("phenotypicSeriesNumber"),
                }
            )
        return {
            "results": results,
            "omim_record": record_metadata,
            "allelic_variant_count": len(allelic_variants),
        }, None

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        symbol, argument_error = _resolve_symbol(arguments)
        if argument_error:
            return argument_error
        assert symbol is not None

        parsed, err = self._fetch(symbol)
        if err:
            return err

        resolved: Optional[str] = None
        if parsed is None:
            # Fix-R27A-3: same retired-symbol/alias resolution as the gene
            # tool -- shared helper, one attempt, no recursion.
            outcome, candidate, candidates = _hgnc_lookup(symbol)
            if outcome == "resolved" and candidate:
                retried, retry_err = self._fetch(candidate)
                if retried is not None and not retry_err:
                    parsed, resolved = retried, candidate
            if parsed is None:
                return {
                    "status": "success",
                    "data": [],
                    "metadata": {
                        "total_results": 0,
                        "phenotype_count": 0,
                        "phenotype_records_complete": True,
                        "allelic_variant_count": 0,
                        "allelic_variants_returned": False,
                        "query_symbol": symbol,
                        "note": _not_found_note(symbol, outcome, candidates),
                        "transport_security": "unencrypted_http_upstream",
                    },
                }

        results = parsed["results"]
        metadata: Dict[str, Any] = {
            "total_results": len(results),
            "phenotype_count": len(results),
            "phenotype_records_complete": True,
            "omim_record": parsed["omim_record"],
            "allelic_variant_count": parsed["allelic_variant_count"],
            "allelic_variants_returned": False,
            "allelic_variants_note": (
                "This phenotype-focused tool reports the source count but does not "
                "return OMIM allelic-variant narratives."
            ),
            "query_symbol": symbol,
            "source": "MARRVEL / OMIM",
            "transport_security": "unencrypted_http_upstream",
        }
        if resolved:
            metadata["resolved_symbol"] = resolved
            metadata["resolved_note"] = _substitution_note(symbol, resolved)
        return {
            "status": "success",
            "data": results,
            "metadata": metadata,
        }


# Model-organism taxon IDs that MARRVEL's DIOPT ortholog integration maps a
# human gene onto, with a human-readable name. DIOPT (DRSC Integrative Ortholog
# Prediction Tool) covers yeasts that the Alliance of Genome Resources does not,
# so these are listed explicitly rather than looked up elsewhere.
_DIOPT_TAXA = {
    4896: "Schizosaccharomyces pombe (fission yeast)",
    4932: "Saccharomyces cerevisiae (budding yeast)",
    6239: "Caenorhabditis elegans (worm)",
    7227: "Drosophila melanogaster (fly)",
    7955: "Danio rerio (zebrafish)",
    8364: "Xenopus tropicalis (frog)",
    10090: "Mus musculus (mouse)",
    10116: "Rattus norvegicus (rat)",
}


def _normalize_phenotypes(raw: Any) -> List[Dict[str, Any]]:
    """Flatten a MARRVEL/DIOPT phenotype list to {id, name, evidence}."""
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        ontology = item.get("ontology") or {}
        if not isinstance(ontology, dict):
            ontology = {}
        out.append(
            {
                "id": item.get("id") or ontology.get("id"),
                "name": ontology.get("name"),
                "evidence": item.get("evidence"),
            }
        )
    return out


@register_tool("MARRVELDioptOrthologTool")
class MARRVELDioptOrthologTool(BaseTool):
    """DIOPT orthologs of a human gene across model organisms, with their
    model-organism phenotypes, via MARRVEL."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("fields", {}).get("timeout", 30)

    def _resolve_entrez_id(
        self, symbol: str
    ) -> Tuple[Optional[int], Optional[str], Optional[Dict[str, Any]]]:
        """Resolve an HGNC symbol to its Entrez gene ID via MARRVEL's gene
        endpoint, retrying once through HGNC for a retired symbol/alias.

        Returns ``(entrez_id, resolved_symbol, error_or_empty_response)``. The
        third element is a complete response dict either for a hard error or for
        a clean not-found (status success, empty data); in both cases the caller
        returns it unchanged.
        """

        def fetch(
            sym: str,
        ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
            url = f"{MARRVEL_BASE}/gene/taxonId/{HUMAN_TAXON}/symbol/{sym}"
            try:
                resp = requests.get(
                    url, headers={"Accept": "application/json"}, timeout=self.timeout
                )
                if resp.status_code == 404:
                    return None, None
                resp.raise_for_status()
                rec = resp.json()
            except requests.exceptions.Timeout:
                return None, {
                    "status": "error",
                    "error": f"MARRVEL request timed out after {self.timeout}s",
                }
            except requests.exceptions.RequestException as e:
                return None, {
                    "status": "error",
                    "error": f"MARRVEL request failed: {e}",
                }
            except ValueError:
                return None, {
                    "status": "error",
                    "error": "MARRVEL returned a non-JSON response",
                }
            if not isinstance(rec, dict) or not rec:
                return None, None
            return rec, None

        rec, err = fetch(symbol)
        if err:
            return None, None, err
        resolved: Optional[str] = None
        if rec is None:
            outcome, candidate, candidates = _hgnc_lookup(symbol)
            if outcome == "resolved" and candidate:
                retried, retry_err = fetch(candidate)
                if retried is not None and not retry_err:
                    rec, resolved = retried, candidate
            if rec is None:
                return (
                    None,
                    None,
                    {
                        "status": "success",
                        "data": {},
                        "metadata": {
                            "total_results": 0,
                            "query_symbol": symbol,
                            "note": _not_found_note(symbol, outcome, candidates),
                            "transport_security": "unencrypted_http_upstream",
                        },
                    },
                )
        entrez_id = rec.get("entrezId")
        if not isinstance(entrez_id, int):
            return (
                None,
                None,
                {
                    "status": "error",
                    "error": "MARRVEL did not return an Entrez gene ID for this symbol",
                },
            )
        return entrez_id, resolved, None

    def _fetch_orthologs(
        self, entrez_id: int
    ) -> Tuple[Optional[List[Any]], Optional[Dict[str, Any]]]:
        url = f"{MARRVEL_BASE}/diopt/ortholog/gene/entrezId/{entrez_id}"
        try:
            resp = requests.get(
                url, headers={"Accept": "application/json"}, timeout=self.timeout
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.Timeout:
            return None, {
                "status": "error",
                "error": f"MARRVEL request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return None, {"status": "error", "error": f"MARRVEL request failed: {e}"}
        except ValueError:
            return None, {
                "status": "error",
                "error": "MARRVEL returned a non-JSON response",
            }
        if not isinstance(data, list):
            return None, {
                "status": "error",
                "error": "MARRVEL returned an unexpected DIOPT ortholog shape",
            }
        return data, None

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        entrez_arg = arguments.get("entrez_id")
        query_symbol: Optional[str] = None
        resolved: Optional[str] = None

        if entrez_arg is not None:
            try:
                entrez_id = int(entrez_arg)
            except (TypeError, ValueError):
                return {"status": "error", "error": "'entrez_id' must be an integer"}
        else:
            symbol, argument_error = _resolve_symbol(arguments)
            if argument_error:
                return argument_error
            assert symbol is not None
            query_symbol = symbol
            entrez_id, resolved, early = self._resolve_entrez_id(symbol)
            if early is not None:
                return early
            assert entrez_id is not None

        orthologs, err = self._fetch_orthologs(entrez_id)
        if err:
            return err
        assert orthologs is not None

        normalized: List[Dict[str, Any]] = []
        organisms_present = set()
        for o in orthologs:
            if not isinstance(o, dict):
                continue
            gene2 = o.get("gene2") or {}
            if not isinstance(gene2, dict):
                gene2 = {}
            taxon = o.get("taxonId2")
            organisms_present.add(taxon)
            phenotypes = _normalize_phenotypes(gene2.get("phenotypes"))
            impc = _normalize_phenotypes(gene2.get("impcPhenotypes"))
            gos = gene2.get("gos")
            # Each ortholog carries the identifiers that address it in its own
            # model-organism resource: gene2.xref (ensemblId, and mgiId for
            # mouse / zfinId / rgdId / sgdId etc. for the other organisms),
            # plus flyBaseId for fly and the locusType. These were dropped, so
            # an ortholog named only by symbol + Entrez could not be opened in
            # MGI, FlyBase, ZFIN or Ensembl -- the step after "pick a model
            # organism" that this tool's description is for. Pass the whole
            # xref through so no organism's cross-reference is silently lost.
            ortholog_xref = gene2.get("xref")
            if not isinstance(ortholog_xref, dict):
                ortholog_xref = {}
            normalized.append(
                {
                    "organism_taxon_id": taxon,
                    "organism": _DIOPT_TAXA.get(taxon, f"taxon:{taxon}"),
                    "ortholog_symbol": gene2.get("symbol"),
                    "ortholog_entrez_id": gene2.get("entrezId"),
                    "ortholog_uniprot_id": gene2.get("uniprotKBId"),
                    "ortholog_ensembl_id": ortholog_xref.get("ensemblId"),
                    "ortholog_mgi_id": ortholog_xref.get("mgiId"),
                    "ortholog_flybase_id": gene2.get("flyBaseId"),
                    "ortholog_locus_type": gene2.get("locusType"),
                    "ortholog_xref": ortholog_xref,
                    "diopt_score": o.get("score"),
                    "confidence": o.get("confidence"),
                    "best_score": o.get("bestScore"),
                    "best_score_reverse": o.get("bestScoreRev"),
                    "phenotypes": phenotypes,
                    "phenotype_count": len(phenotypes),
                    "impc_phenotypes": impc,
                    "go_term_count": len(gos) if isinstance(gos, list) else 0,
                }
            )

        organisms = sorted(
            {
                _DIOPT_TAXA.get(t, f"taxon:{t}")
                for t in organisms_present
                if t is not None
            }
        )
        metadata: Dict[str, Any] = {
            "total_results": len(normalized),
            "human_entrez_id": entrez_id,
            "organisms": organisms,
            "source": "MARRVEL / DIOPT (DRSC Integrative Ortholog Prediction Tool)",
            "transport_security": "unencrypted_http_upstream",
            "note": (
                "diopt_score is the number of ortholog-prediction algorithms (of "
                "~18 in DIOPT) that call this pairing; confidence is DIOPT's "
                "high/moderate/low tier; best_score/best_score_reverse flag the "
                "reciprocal best hit. phenotypes are the model organism's own "
                "phenotype-ontology terms. GO annotations are counted only here "
                "(go_term_count) and not returned in full -- use a dedicated GO "
                "tool for those. Unlike Alliance_get_gene_orthologs (needs a "
                "member-prefixed gene ID, omits yeast and returns no phenotype "
                "terms), this covers budding/fission yeast and bundles each "
                "ortholog's phenotypes for rare-disease model selection."
            ),
        }
        if query_symbol:
            metadata["query_symbol"] = query_symbol
        if resolved:
            metadata["resolved_symbol"] = resolved
            metadata["resolved_note"] = _substitution_note(query_symbol, resolved)

        return {
            "status": "success",
            "data": {
                "human_symbol": (orthologs[0].get("gene1") or {}).get("symbol")
                if orthologs and isinstance(orthologs[0], dict)
                else (resolved or query_symbol),
                "human_entrez_id": entrez_id,
                "ortholog_count": len(normalized),
                "orthologs": normalized,
            },
            "metadata": metadata,
        }
