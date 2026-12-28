# dfam_tool.py
"""
Dfam tool for ToolUniverse.

Dfam is a comprehensive database of transposable element (TE) and repetitive
DNA families with consensus sequences, profile HMMs, and genome annotations.
Maintained by the Institute for Systems Biology and partners.

API: https://www.dfam.org/api/
No authentication required.
"""

from urllib.parse import quote

import requests
from typing import Any, Dict, Optional
from .base_tool import BaseTool
from .species_forms import Form, find_species, species_params
from .tool_registry import register_tool

DFAM_BASE_URL = "https://www.dfam.org/api"
# Other names ('Primates') are looked up in Dfam's own taxonomy.
CLADE = Form(lambda s: s.taxid, lambda text: text, "")
# Dfam files a family under the clade it arose in, so AluY is filed under Simiiformes
# and MIR under Mammalia, not under Homo sapiens.
CLADE_RELATIVES = ("ancestors", "descendants", "both", "none")


@register_tool("DfamTool")
class DfamTool(BaseTool):
    """
    Tool for querying Dfam transposable element / repeat element database.

    Supports:
    - Search TE families by name prefix, clade (taxon ID), and repeat type
    - Get detailed family info including consensus sequence and classification
    - Get TE annotation hits for genomic regions

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "search_families")

    @species_params(clade=CLADE)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Dfam API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Dfam API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to Dfam API"}
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else "unknown"
            if status == 404:
                return {
                    "status": "error",
                    "error": "Resource not found in Dfam. Check the accession or query.",
                }
            return {"status": "error", "error": f"Dfam API HTTP {status}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint."""
        if self.endpoint == "search_families":
            return self._search_families(arguments)
        elif self.endpoint == "get_family":
            return self._get_family(arguments)
        elif self.endpoint == "get_annotations":
            return self._get_annotations(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _unknown_clade(self, name: str) -> Optional[str]:
        """The error text when Dfam has no clade called ``name``, else None."""
        if name.isdigit():
            if find_species(name):
                return None
            response = requests.get(
                f"{DFAM_BASE_URL}/taxa/{name}", timeout=self.timeout
            )
            if "Taxon Not Found" in response.text:
                return f"Dfam knows no clade with the NCBI taxon id {name}."
            response.raise_for_status()
            # Only Dfam's own record of the taxon lets the search go ahead.
            # Anything else -- a maintenance page served with HTTP 200 -- used
            # to pass, and Dfam then drops the clade filter and answers with
            # every family it holds as if they were this clade's.
            try:
                taxon = response.json()
            except ValueError:
                taxon = None
            if not isinstance(taxon, dict) or str(taxon.get("id")) != name:
                return (
                    "Dfam did not say whether it has the clade with NCBI taxon id "
                    f"{name}, so the search was not run: without that answer Dfam "
                    "drops the clade filter and returns every family it holds."
                )
            return None
        response = requests.get(
            f"{DFAM_BASE_URL}/taxa",
            params=f"name={quote(name)}",  # Dfam refuses '+' for a space
            timeout=self.timeout,
        )
        response.raise_for_status()
        taxa = response.json().get("taxa")
        if not isinstance(taxa, list):
            return (
                f"Dfam did not say whether it has a clade called {name!r}, so the "
                "search was not run. Try again later."
            )
        for taxon in taxa:
            # Two clades of one name are 'Mus <genus>' and 'Mus <subgenus>'.
            if str(taxon.get("name", "")).split(" <")[0].lower() == name.lower():
                return None
        return (
            f"Dfam knows no clade called {name!r}. Give a scientific name "
            "('Primates', 'Homo sapiens'), a usual common name ('human') or an NCBI "
            "taxon id (9443)."
        )

    def _search_families(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search Dfam TE families by name prefix, clade, or repeat type."""
        url = f"{DFAM_BASE_URL}/families"
        params = {"format": "summary"}

        name_prefix = arguments.get("name_prefix")
        if name_prefix:
            params["name_prefix"] = name_prefix

        clade = arguments.get("clade")
        if clade:
            clade = str(clade).strip()
            # Dfam drops the filter without a word when it does not know the clade.
            error = self._unknown_clade(clade)
            if error:
                return {"status": "error", "error": error}
            # Dfam refuses the '+' that requests writes for a space.
            url += f"?clade={quote(clade)}"
            # Dfam ignores a value it does not know, so check it here.
            relatives = arguments.get("clade_relatives") or "ancestors"
            if relatives not in CLADE_RELATIVES:
                return {
                    "status": "error",
                    "error": "clade_relatives must be one of: "
                    + ", ".join(CLADE_RELATIVES),
                }
            if relatives != "none":
                params["clade_relatives"] = relatives

        repeat_type = arguments.get("repeat_type")
        if repeat_type:
            params["type"] = repeat_type

        limit = arguments.get("limit", 20)
        offset = arguments.get("offset", 0)
        if limit is None:
            limit = 20
        if offset is None:
            offset = 0
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 1000
        ):
            return {
                "status": "error",
                "error": "limit must be an integer between 1 and 1000",
            }
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {
                "status": "error",
                "error": "offset must be a non-negative integer",
            }
        params["limit"] = limit
        params["start"] = offset

        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            return {
                "status": "error",
                "error": "Dfam did not answer with a list of families, so this says "
                "nothing about which families exist. Try again later.",
            }
        families = []
        for fam in results:
            families.append(
                {
                    "accession": fam.get("accession"),
                    "name": fam.get("name"),
                    "title": fam.get("title"),
                    "description": fam.get("description"),
                    "length": fam.get("length"),
                    "repeat_type": fam.get("repeat_type_name"),
                    "repeat_subtype": fam.get("repeat_subtype_name"),
                    "classification": fam.get("classification"),
                }
            )

        total = data.get("total_count", len(families))
        returned = len(families)
        has_more = offset + returned < total
        return {
            "status": "success",
            "data": families,
            "metadata": {
                "source": "Dfam (dfam.org)",
                "clade_relatives": relatives if clade else None,
                "total_count": total,
                "returned": returned,
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "truncated": has_more,
                "next_offset": offset + returned if has_more else None,
                "total_is_exact": True,
            },
        }

    def _get_family(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed info for a specific Dfam TE family."""
        accession = arguments.get("accession", "")
        if not accession:
            return {
                "status": "error",
                "error": "accession is required (e.g., 'DF000000003' for AluSc).",
            }

        url = f"{DFAM_BASE_URL}/families/{accession}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        citations = []
        for c in data.get("citations", []):
            citations.append(
                {
                    "pmid": c.get("pmid"),
                    "title": c.get("title"),
                    "authors": c.get("authors"),
                }
            )

        # The protein(s) a retroelement encodes -- gag/pol/env with their
        # translated sequence and model coordinates -- are core TE biology for
        # a family whose description promises "understanding repeat element
        # structure". HERVIP10F (DF000000186) carries three: HERVIP10F_env,
        # _pol, _gag. The raw records also hold an alignment blob (align_data)
        # and internal ids that are not part of the biology, so a curated
        # subset is passed through.
        coding_seqs = []
        for cs in data.get("coding_seqs", []):
            coding_seqs.append(
                {
                    "product": cs.get("product"),
                    "protein_type": cs.get("protein_type"),
                    "description": cs.get("description"),
                    "translation": cs.get("translation"),
                    "start": cs.get("start"),
                    "end": cs.get("end"),
                    "reverse": cs.get("reverse"),
                    "exon_count": cs.get("exon_count"),
                    "percent_identity": cs.get("percent_identity"),
                    "frameshifts": cs.get("frameshifts"),
                    "stop_codons": cs.get("stop_codons"),
                    "external_reference": cs.get("external_reference"),
                }
            )

        return {
            "status": "success",
            "data": {
                "accession": data.get("accession"),
                "name": data.get("name"),
                "version": data.get("version"),
                "title": data.get("title"),
                "description": data.get("description"),
                "length": data.get("length"),
                "classification": data.get("classification"),
                "repeat_type": data.get("repeat_type_name"),
                "repeat_subtype": data.get("repeat_subtype_name"),
                "consensus_sequence": data.get("consensus_sequence"),
                "target_site_cons": data.get("target_site_cons"),
                "hmm_general_threshold": data.get("hmm_general_threshold"),
                "author": data.get("author"),
                "date_created": data.get("date_created"),
                "date_modified": data.get("date_modified"),
                "curation_state": data.get("curation_state_name"),
                "clades": data.get("clades", []),
                "coding_seqs": coding_seqs,
                "features": data.get("features", []),
                "citations": citations,
                "aliases": data.get("aliases", []),
            },
            "metadata": {
                "source": "Dfam (dfam.org)",
            },
        }

    def _get_annotations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get TE annotation hits for a genomic region."""
        assembly = arguments.get("assembly", "hg38")
        chrom = arguments.get("chrom", "")
        start = arguments.get("start")
        end = arguments.get("end")

        if not chrom or start is None or end is None:
            return {
                "status": "error",
                "error": "chrom, start, and end are required (e.g., chrom='chr1', start=10000, end=50000).",
            }

        # Dfam API expects lowercase boolean strings
        nrph = arguments.get("nrph", True)
        params = {
            "assembly": assembly,
            "chrom": chrom,
            "start": int(start),
            "end": int(end),
            "nrph": "true" if nrph else "false",
        }

        url = f"{DFAM_BASE_URL}/annotations"
        response = requests.get(url, params=params, timeout=self.timeout)
        # Dfam's genome-annotation service currently returns a server-side error
        # ("Invalid Input - 101 - undefined", HTTP 405) for every well-formed
        # request, while parameter validation itself passes (chrom/assembly/
        # start/end/family/nrph are all accepted). Surface that as an actionable
        # message rather than a bare "HTTP 405", and point at the endpoints that
        # do work. The other Dfam tools (family search/details) are unaffected.
        if response.status_code == 405 or "Invalid Input" in response.text[:200]:
            return {
                "status": "error",
                "error": (
                    "Dfam's genome-annotation endpoint is currently returning a "
                    "server-side error for all region queries (the request was "
                    "well-formed). This is a transient Dfam infrastructure issue, "
                    "not a problem with the query. Dfam_search_families and "
                    "Dfam_get_family still work; for genome TE annotations you can "
                    "also use the UCSC RepeatMasker track via UCSC_get_track."
                ),
            }
        response.raise_for_status()
        data = response.json()

        hits = data.get("hits", [])
        annotations = []
        for hit in hits[:50]:  # Limit to 50 hits to avoid huge responses
            annotations.append(
                {
                    "accession": hit.get("accession"),
                    "query": hit.get("query"),
                    "type": hit.get("type"),
                    "strand": hit.get("strand"),
                    "bit_score": hit.get("bit_score"),
                    "e_value": hit.get("e_value"),
                    "seq_start": hit.get("seq_start"),
                    "seq_end": hit.get("seq_end"),
                    "ali_start": hit.get("ali_start"),
                    "ali_end": hit.get("ali_end"),
                    "model_start": hit.get("model_start"),
                    "model_end": hit.get("model_end"),
                }
            )

        return {
            "status": "success",
            "data": annotations,
            "metadata": {
                "source": "Dfam (dfam.org)",
                "assembly": assembly,
                "region": f"{chrom}:{start}-{end}",
                "total_hits": len(hits),
                "returned": len(annotations),
            },
        }
