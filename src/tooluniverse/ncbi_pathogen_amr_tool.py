"""NCBI Pathogen Detection AMR tools.

Wraps the public query backend behind the NCBI Pathogen Detection browsers
(https://www.ncbi.nlm.nih.gov/pathogens/). Two complementary resources:

* MicroBIGG-E (Solr collection ``amr``) - every AMR / stress-response /
  virulence gene element that AMRFinderPlus has identified across the
  sequenced isolates in NCBI Pathogen Detection. One row per gene hit, with
  organism, location, %coverage/%identity and the closest reference.
* AMRFinderPlus Reference Gene Catalog (Solr collection ``refgene``) - the
  curated catalogue of known resistance / stress / virulence alleles with
  gene family, product name, RefSeq / GenBank accessions and PubMed references.

The backend speaks an "ngram" query DSL:
  [display()].from(<collection>).usingschema(/schema/pathogen).matching(<clause>)
Field filters inside ``matching`` use ``field==["value"]``; free text uses
``q=="text"``. Responses are JSON with records under ngout.data.content and a
total under ngout.data.totalCount.
"""

from typing import Any, Dict, List, Optional

import requests

from tooluniverse.base_tool import BaseTool
from tooluniverse.tool_registry import register_tool

_BACKEND = "https://www.ncbi.nlm.nih.gov/pathogens/pathogens-srv/"
_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


#: Every filterable field in the pathogen schema has a lower-cased twin named
#: <field>_nocase; querying that one with a lower-cased token makes a filter
#: case-insensitive without changing which records match.
_NOCASE_SUFFIX = "_nocase"


def _clean(value: Any) -> str:
    """Strip characters that would break the ngram DSL."""
    return str(value).replace("\\", "").replace('"', "").strip()


@register_tool("NCBIPathogenAMRTool")
class NCBIPathogenAMRTool(BaseTool):
    """Query NCBI Pathogen Detection AMR resources (MicroBIGG-E, refgene)."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if operation == "search_amr_elements":
            return self._query(
                collection="amr",
                arguments=arguments,
                field_map={
                    "element_symbol": "element_symbol_nocase",
                    "organism": "taxgroup_name_nocase",
                    "element_type": "type",
                    "drug_class": "class",
                },
            )
        if operation == "reference_gene_lookup":
            return self._query(
                collection="refgene",
                arguments=arguments,
                field_map={
                    "allele": "allele_nocase",
                    "gene_family": "gene_family_nocase",
                    "element_type": "type",
                    "drug_class": "class",
                },
            )
        return {
            "status": "error",
            "error": (
                "Missing or unknown 'operation'. Use 'search_amr_elements' or "
                "'reference_gene_lookup'."
            ),
        }

    def _query(
        self,
        collection: str,
        arguments: Dict[str, Any],
        field_map: Dict[str, str],
    ) -> Dict[str, Any]:
        clauses: List[str] = []
        for arg_name, field_name in field_map.items():
            value = arguments.get(arg_name)
            if value:
                token = _clean(value)
                if field_name in ("type", "class"):
                    token = token.upper()
                elif field_name.endswith(_NOCASE_SUFFIX):
                    # The case-sensitive field answers a mis-cased value with
                    # an ordinary empty result set, which reads as "NCBI has no
                    # such gene". Measured live 2026-12-29:
                    #   element_symbol==["blandm-1"]         -> 0
                    #   element_symbol_nocase==["blandm-1"]  -> 42,400
                    #   taxgroup_name==["klebsiella pneumoniae"]        -> 0
                    #   taxgroup_name_nocase==["klebsiella pneumoniae"] -> 6,949,087
                    # and the _nocase field returns the same total as the
                    # correctly-cased exact field (blaNDM-1: 42,400 both;
                    # mecA: 151,538 both), so this only recovers the silent
                    # zeroes -- it does not widen a match.
                    token = token.lower()
                clauses.append(f'{field_name}==["{token}"]')

        query = arguments.get("query")
        if query:
            query_token = _clean(query)
            if query_token:
                clauses.append(f'q=="{query_token}"')

        if not clauses:
            return {
                "status": "error",
                "error": (
                    "Provide at least one filter: 'query' and/or a field such "
                    "as " + ", ".join(sorted(field_map)) + "."
                ),
            }

        limit = self._bounded_int(arguments.get("limit"), default=20, lo=1, hi=200)
        start = self._bounded_int(arguments.get("start"), default=0, lo=0, hi=100000)

        matching = " and ".join(clauses)
        ngram = (
            f"[display()].from({collection})"
            f".usingschema(/schema/pathogen).matching({matching})"
        )
        payload = {
            "action": "retrieve",
            "collection": collection,
            "q": ngram,
            "limit": limit,
            "start": start,
        }

        try:
            response = requests.post(
                _BACKEND,
                data=payload,
                headers={"User-Agent": _UA},
                timeout=30,
            )
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "Request timed out after 30s"}
        except requests.exceptions.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else "?"
            return {"status": "error", "error": f"HTTP error {code}"}
        except requests.exceptions.RequestException as exc:
            return {"status": "error", "error": f"Request failed: {exc}"}
        except ValueError:
            return {"status": "error", "error": "Response was not valid JSON"}

        if not isinstance(data, dict) or not data.get("success", False):
            message = ""
            if isinstance(data, dict):
                message = str(data.get("error") or data.get("message") or "")
            return {
                "status": "error",
                "error": f"Backend reported failure. {message}".strip(),
            }

        ngout = data.get("ngout") or {}
        payload_data = ngout.get("data") or {}
        results = payload_data.get("content") or []
        total: Optional[int] = payload_data.get("totalCount")

        return {
            "status": "success",
            "total_count": total,
            "count": len(results),
            "results": results,
        }

    @staticmethod
    def _bounded_int(value: Any, default: int, lo: int, hi: int) -> int:
        try:
            if value is None:
                return default
            ivalue = int(value)
        except (TypeError, ValueError):
            return default
        return max(lo, min(hi, ivalue))
