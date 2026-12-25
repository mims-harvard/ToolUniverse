"""
Allen Brain Atlas REST API tool for ToolUniverse.

The Allen Brain Atlas provides comprehensive gene expression data across
the mouse and human brain, including in situ hybridization (ISH) data,
brain structure ontologies, and spatial gene expression.

API Documentation: https://help.brain-map.org/display/api/Allen+Brain+Atlas+API
No authentication required.
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool

ALLEN_BRAIN_BASE_URL = "https://api.brain-map.org/api/v2"


def _query_failure(result):
    """Turn an RMA ``success: false`` body into an error that says why.

    The API puts the parse or validation message in ``msg``; it used to be
    discarded in favour of a fixed "query failed" string.
    """
    if result.get("success"):
        return None
    message = result.get("msg")
    detail = str(message).splitlines()[0][:300] if message else ""
    return {
        "status": "error",
        "error": "Allen Brain Atlas query failed" + (f": {detail}" if detail else ""),
    }


def _match_note(is_acronym: bool, folded: bool):
    """Say how the value was matched, since case carries meaning here."""
    if not is_acronym:
        return {"acronym_match": None}
    return {
        "acronym_match": "case-insensitive (no exact match)" if folded else "exact",
        "matched_case_insensitively": folded,
    }


def _rma_value_error(field: str, value: str):
    """RMA string literals are single-quoted and have no escape for a quote.

    A gene name like "5'-nucleotidase" makes the criteria unparseable; the API
    then answers success=false and the caller used to see only
    "Allen Brain Atlas query failed". Refuse it with a reason instead.
    """
    if value and "'" in str(value):
        return {
            "status": "error",
            "error": (
                f"{field} may not contain an apostrophe: the Allen Brain Atlas "
                "query language has no escape for one inside a quoted value. "
                f"Search for a part of the name without it, e.g. "
                f"'{value.split(chr(39))[0] or value.split(chr(39))[-1]}'."
            ),
            "parameter": field,
        }
    return None


@register_tool("AllenBrainTool")
class AllenBrainTool(BaseTool):
    """Tool for querying the Allen Brain Atlas REST API."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.query_type = tool_config.get("fields", {}).get("query_type", "gene_search")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Allen Brain Atlas API call."""
        try:
            query_type = self.query_type

            if query_type == "gene_search":
                return self._search_genes(arguments)
            elif query_type == "structure_search":
                return self._search_structures(arguments)
            elif query_type == "expression_data":
                return self._get_expression_data(arguments)
            elif query_type == "structure_lookup":
                return self._get_structure_by_id(arguments)
            elif query_type == "structure_unionize":
                return self._get_structure_unionize(arguments)
            else:
                return {"status": "error", "error": f"Unknown query type: {query_type}"}

        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Allen Brain Atlas API request timed out after {self.timeout} seconds",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to Allen Brain Atlas API.",
            }
        except requests.exceptions.HTTPError as e:
            # `bool(e.response)` is `requests.Response.ok`, which is False for
            # every 4xx/5xx response -- so `e.response else "unknown"` always
            # discarded the real status code on an actual HTTP error (same bug
            # confirmed live in the sibling NeuroMorpho tool). Use an explicit
            # None check instead.
            status = e.response.status_code if e.response is not None else "unknown"
            return {
                "status": "error",
                "error": f"Allen Brain Atlas API HTTP error: {status}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying Allen Brain Atlas: {str(e)}",
            }

    def _make_rma_query(
        self, criteria: str, num_rows: int = 50, start_row: int = 0, include: str = None
    ) -> Dict[str, Any]:
        """Execute an RMA query against the Allen Brain Atlas API."""
        url = f"{ALLEN_BRAIN_BASE_URL}/data/query.json"
        params = {"criteria": criteria, "num_rows": num_rows, "start_row": start_row}
        if include:
            params["include"] = include
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _pagination_controls(arguments: Dict[str, Any]):
        num_rows = arguments.get("num_rows", 50)
        if (
            isinstance(num_rows, bool)
            or not isinstance(num_rows, int)
            or not 1 <= num_rows <= 2000
        ):
            return {
                "status": "error",
                "error": "num_rows must be an integer between 1 and 2000",
                "parameter": "num_rows",
            }
        start_row = arguments.get("start_row", 0)
        if (
            isinstance(start_row, bool)
            or not isinstance(start_row, int)
            or start_row < 0
        ):
            return {
                "status": "error",
                "error": "start_row must be a non-negative integer",
                "parameter": "start_row",
            }
        return num_rows, start_row

    @staticmethod
    def _page_metadata(result, returned, num_rows, start_row):
        total = result.get("total_rows", returned)
        upstream_returned = result.get("num_rows", returned)
        has_more = start_row + upstream_returned < total
        truncated = start_row > 0 or has_more
        return {
            "total_results": total,
            "total_results_is_exact": True,
            "returned": returned,
            "upstream_rows_returned": upstream_returned,
            "num_rows": num_rows,
            "start_row": start_row,
            "has_more": has_more,
            "next_start_row": start_row + upstream_returned if has_more else None,
            "truncated": truncated,
            "result_set_complete": not truncated,
        }

    def _acronym_query(
        self, template: str, acronym: str, num_rows: int, start_row: int
    ):
        """Run an acronym query, exact first, case-insensitive only if empty.

        Case carries meaning in the atlas -- structure 'IC' is the inferior
        colliculus and 'ic' the internal capsule -- so an exactly spelt acronym
        must keep its exact answer. Falling back to $il only when $eq matched
        nothing is what rescues 'gad1' and 'ca1' without widening a correct
        call. Returns (result, matched_case_insensitively).
        """
        result = self._make_rma_query(
            template.format(op="eq", value=acronym),
            num_rows=num_rows,
            start_row=start_row,
        )
        if result.get("success") and not result.get("msg") and start_row == 0:
            fallback = self._make_rma_query(
                template.format(op="il", value=acronym),
                num_rows=num_rows,
                start_row=start_row,
            )
            if fallback.get("success") and fallback.get("msg"):
                return fallback, True
        return result, False

    def _search_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for genes by acronym or name."""
        gene_acronym = arguments.get("gene_acronym", "")
        gene_name = arguments.get("gene_name", "")
        controls = self._pagination_controls(arguments)
        if isinstance(controls, dict):
            return controls
        num_rows, start_row = controls

        bad = _rma_value_error("gene_acronym", gene_acronym) or _rma_value_error(
            "gene_name", gene_name
        )
        if bad:
            return bad

        folded = False
        if gene_acronym:
            result, folded = self._acronym_query(
                "model::Gene,rma::criteria,[acronym${op}'{value}']",
                gene_acronym,
                num_rows,
                start_row,
            )
        elif gene_name:
            criteria = f"model::Gene,rma::criteria,[name$il'*{gene_name}*']"
            result = self._make_rma_query(
                criteria, num_rows=num_rows, start_row=start_row
            )
        else:
            return {
                "status": "error",
                "error": "Either gene_acronym or gene_name is required",
            }

        failure = _query_failure(result)
        if failure:
            return failure

        records = result.get("msg", [])
        metadata = self._page_metadata(result, len(records), num_rows, start_row)
        metadata.update(_match_note(bool(gene_acronym), folded))
        return {
            "status": "success",
            "data": records,
            "metadata": metadata,
        }

    def _search_structures(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for brain structures by acronym or name."""
        acronym = arguments.get("acronym", "")
        name = arguments.get("name", "")
        controls = self._pagination_controls(arguments)
        if isinstance(controls, dict):
            return controls
        num_rows, start_row = controls

        bad = _rma_value_error("acronym", acronym) or _rma_value_error("name", name)
        if bad:
            return bad

        folded = False
        if acronym:
            result, folded = self._acronym_query(
                "model::Structure,rma::criteria,[acronym${op}'{value}']",
                acronym,
                num_rows,
                start_row,
            )
        elif name:
            criteria = f"model::Structure,rma::criteria,[name$il'*{name}*']"
            result = self._make_rma_query(
                criteria, num_rows=num_rows, start_row=start_row
            )
        else:
            return {"status": "error", "error": "Either acronym or name is required"}

        failure = _query_failure(result)
        if failure:
            return failure

        records = result.get("msg", [])
        metadata = self._page_metadata(result, len(records), num_rows, start_row)
        metadata.update(_match_note(bool(acronym), folded))
        return {
            "status": "success",
            "data": records,
            "metadata": metadata,
        }

    def _get_expression_data(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get gene expression data sets for a gene."""
        gene_acronym = arguments.get("gene_acronym", "")
        product_id = arguments.get("product_id", 1)  # 1=Mouse Brain ISH
        controls = self._pagination_controls(arguments)
        if isinstance(controls, dict):
            return controls
        num_rows, start_row = controls

        if not gene_acronym:
            return {"status": "error", "error": "gene_acronym is required"}
        bad = _rma_value_error("gene_acronym", gene_acronym)
        if bad:
            return bad

        template = (
            "model::SectionDataSet,"
            "rma::criteria,"
            "genes[acronym${op}'{value}'],"
            f"products[id$eq{product_id}]"
        )
        result = self._make_rma_query(
            template.format(op="eq", value=gene_acronym),
            num_rows=num_rows,
            start_row=start_row,
            include="genes",
        )
        folded = False
        if result.get("success") and not result.get("msg") and start_row == 0:
            fallback = self._make_rma_query(
                template.format(op="il", value=gene_acronym),
                num_rows=num_rows,
                start_row=start_row,
                include="genes",
            )
            if fallback.get("success") and fallback.get("msg"):
                result, folded = fallback, True
        failure = _query_failure(result)
        if failure:
            return failure

        all_records = result.get("msg", [])
        # Filter out QC-failed experiments so callers only see usable datasets
        records = [r for r in all_records if not r.get("failed", False)]
        return {
            "status": "success",
            "data": records,
            "metadata": {
                **self._page_metadata(result, len(records), num_rows, start_row),
                "total_results": None,
                "total_results_is_exact": False,
                "total_results_including_failed": result.get(
                    "total_rows", len(all_records)
                ),
                "failed_rows_on_page": len(all_records) - len(records),
                "usable_total_is_unknown": True,
                "gene_acronym": gene_acronym,
                "product_id": product_id,
                **_match_note(True, folded),
            },
        }

    def _get_structure_unionize(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get quantified per-structure expression values for an ISH dataset.

        Queries the StructureUnionize model, which aggregates ISH expression
        signal over every annotated brain structure for one SectionDataSet,
        yielding numeric spatial expression: expression_energy,
        expression_density, sum_expressing_pixels, plus the structure record.
        """
        section_data_set_id = arguments.get("section_data_set_id")
        if section_data_set_id is None:
            return {
                "status": "error",
                "error": "section_data_set_id is required",
            }

        controls = self._pagination_controls(arguments)
        if isinstance(controls, dict):
            return controls
        num_rows, start_row = controls
        include_structure = arguments.get("include_structure", True)

        criteria = (
            f"model::StructureUnionize,"
            f"rma::criteria,"
            f"[section_data_set_id$eq{section_data_set_id}]"
        )
        include = "structure" if include_structure else None

        result = self._make_rma_query(
            criteria,
            num_rows=num_rows,
            start_row=start_row,
            include=include,
        )
        failure = _query_failure(result)
        if failure:
            return failure

        records = result.get("msg", [])
        return {
            "status": "success",
            "data": records,
            "metadata": {
                **self._page_metadata(result, len(records), num_rows, start_row),
                "section_data_set_id": section_data_set_id,
            },
        }

    def _get_structure_by_id(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a brain structure by its numeric ID."""
        structure_id = arguments.get("structure_id")
        if structure_id is None:
            return {"status": "error", "error": "structure_id is required"}

        criteria = f"model::Structure,rma::criteria,[id$eq{structure_id}]"
        result = self._make_rma_query(criteria, num_rows=1)
        failure = _query_failure(result)
        if failure:
            return failure

        records = result.get("msg", [])
        if not records:
            return {
                "status": "error",
                "error": f"Structure not found with id: {structure_id}",
            }

        return {
            "status": "success",
            "data": records[0],
            "metadata": {"total_results": 1},
        }
