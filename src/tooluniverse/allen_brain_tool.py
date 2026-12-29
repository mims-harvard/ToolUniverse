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

# Allen's own StructureGraph table, read live from
# model::StructureGraph on 2026-12-29. A structure id is only unique inside
# one graph: 'CA1' alone matches nine structures spread over the adult mouse
# atlas, two developing-mouse atlases and the human atlas, and the record
# itself names only the numeric graph_id. The species is the one the graph's
# own name states; graphs whose name names no species keep None.
_STRUCTURE_GRAPHS = {
    1: ("Mouse Brain Atlas", "mouse"),
    2: ("Mouse Spinal Cord Segments", "mouse"),
    3: ("Human Brain: ISH Sampling", "human"),
    4: ("Developing Mouse Brain Atlas (April 2009)", "mouse"),
    5: ("Mouse Spinal Cord Atlas", "mouse"),
    8: ("Non-Human Primate Brain Atlas", "non-human primate"),
    10: ("Human Brain Atlas", "human"),
    13: ("Developing Mouse Brain Atlas (March 2010)", "mouse"),
    15: ("Glioblastoma", None),
    16: ("Developing Human Brain Atlas", "human"),
    17: ("Developing Mouse 3", "mouse"),
    112755225: (
        "Developing Mouse Brain Atlas for manual annotation project (September 2010)",
        "mouse",
    ),
    121136656: ("Developing Human Brain: ISH Sampling", "human"),
    308884502: ("Mouse: Sampling", "mouse"),
    552241923: ("Cortical Layers for Mouse Cell Types", "mouse"),
    573995413: ("Cortical Layers for Human Cell Types", "human"),
    1023285326: ("Uber-anatomy Ontology", None),
}

_GRAPH_SPECIES = sorted(
    {species for _, species in _STRUCTURE_GRAPHS.values() if species}
)


def _graph_note(graph_id):
    """Name the atlas (and species) a structure id belongs to."""
    name, species = _STRUCTURE_GRAPHS.get(graph_id, (None, None))
    return {
        "graph_id": graph_id,
        "structure_graph_name": name,
        "species": species,
    }


def _annotate_structures(records):
    """Add the atlas/species label to every structure record in place."""
    for record in records:
        if isinstance(record, dict):
            record["structure_graph"] = _graph_note(record.get("graph_id"))
    return records


def _graphs_on_page(records):
    """The distinct atlases a page of structures came from."""
    seen = {}
    for record in records:
        if isinstance(record, dict):
            graph_id = record.get("graph_id")
            seen.setdefault(graph_id, _graph_note(graph_id))
    return list(seen.values())


def _graph_filter(arguments):
    """Turn graph_id/species into an RMA clause; returns (clause, note, error)."""
    graph_id = arguments.get("graph_id")
    species = arguments.get("species")
    if graph_id is not None:
        if isinstance(graph_id, bool) or not isinstance(graph_id, int):
            return (
                None,
                None,
                {
                    "status": "error",
                    "error": "graph_id must be an integer structure-graph id",
                    "parameter": "graph_id",
                },
            )
        if species:
            return (
                None,
                None,
                {
                    "status": "error",
                    "error": "Give graph_id or species, not both.",
                    "parameter": "species",
                },
            )
        return f"[graph_id$eq{graph_id}]", {"graph_id": graph_id}, None
    if species:
        wanted = str(species).strip().lower()
        ids = [
            gid
            for gid, (_, graph_species) in sorted(_STRUCTURE_GRAPHS.items())
            if graph_species == wanted
        ]
        if not ids:
            return (
                None,
                None,
                {
                    "status": "error",
                    "error": (
                        f"No Allen structure graph is labelled species '{species}'. "
                        f"Known species: {', '.join(_GRAPH_SPECIES)}."
                    ),
                    "parameter": "species",
                },
            )
        clause = "[graph_id$in" + ",".join(str(gid) for gid in ids) + "]"
        return clause, {"species": wanted, "graph_ids": ids}, None
    return "", None, None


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
                f"Search for the longest part of the name without it, "
                f"e.g. '{max(str(value).split(chr(39)), key=len)}'."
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

        graph_clause, graph_note, graph_error = _graph_filter(arguments)
        if graph_error:
            return graph_error

        folded = False
        if acronym:
            result, folded = self._acronym_query(
                "model::Structure,rma::criteria,[acronym${op}'{value}']" + graph_clause,
                acronym,
                num_rows,
                start_row,
            )
        elif name:
            criteria = (
                f"model::Structure,rma::criteria,[name$il'*{name}*']" + graph_clause
            )
            result = self._make_rma_query(
                criteria, num_rows=num_rows, start_row=start_row
            )
        else:
            return {"status": "error", "error": "Either acronym or name is required"}

        failure = _query_failure(result)
        if failure:
            return failure

        records = _annotate_structures(result.get("msg", []))
        metadata = self._page_metadata(result, len(records), num_rows, start_row)
        metadata.update(_match_note(bool(acronym), folded))
        # A structure id is only unique inside one graph, and the same acronym
        # exists in the mouse, developing-mouse and human atlases at once.
        metadata["graph_filter"] = graph_note
        metadata["structure_graphs_on_page"] = _graphs_on_page(records)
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
        # `products` is included so the answer names the product it is about.
        # Product 2 is Allen's *Human* Brain Microarray, and a case-folded
        # acronym match crosses species silently: gene_acronym='Gad1' with
        # product_id=2 answers with 153 human GAD1 microarray datasets.
        result = self._make_rma_query(
            template.format(op="eq", value=gene_acronym),
            num_rows=num_rows,
            start_row=start_row,
            include="genes,products",
        )
        folded = False
        if result.get("success") and not result.get("msg") and start_row == 0:
            fallback = self._make_rma_query(
                template.format(op="il", value=gene_acronym),
                num_rows=num_rows,
                start_row=start_row,
                include="genes,products",
            )
            if fallback.get("success") and fallback.get("msg"):
                result, folded = fallback, True
        failure = _query_failure(result)
        if failure:
            return failure

        all_records = result.get("msg", [])
        # Filter out QC-failed experiments so callers only see usable datasets
        records = [r for r in all_records if not r.get("failed", False)]
        metadata = {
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
            **self._product_and_species(all_records, gene_acronym),
        }
        return {
            "status": "success",
            "data": records,
            "metadata": metadata,
        }

    @staticmethod
    def _product_and_species(records, requested_acronym):
        """Name the product and species the returned datasets are about."""
        products, species, acronyms = [], [], []
        for record in records:
            for product in record.get("products") or []:
                name = product.get("name")
                if name and name not in products:
                    products.append(name)
                organism = product.get("species")
                if organism and organism not in species:
                    species.append(organism)
            for gene in record.get("genes") or []:
                acronym = gene.get("acronym")
                if acronym and acronym not in acronyms:
                    acronyms.append(acronym)
        note = {
            "product_names": products or None,
            "product_species": species or None,
            "gene_acronyms_matched": acronyms or None,
        }
        crossed = [acronym for acronym in acronyms if acronym != str(requested_acronym)]
        if crossed:
            note["gene_acronym_differs_from_request"] = (
                f"Requested '{requested_acronym}', matched "
                f"{', '.join(repr(a) for a in crossed)}"
                + (f" in {', '.join(species)} data" if species else "")
                + ". Allen spells a gene differently per organism, so check "
                "product_species before reading these as the species you asked "
                "about."
            )
        return note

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

        records = _annotate_structures(result.get("msg", []))
        if not records:
            return {
                "status": "error",
                "error": f"Structure not found with id: {structure_id}",
            }

        return {
            "status": "success",
            "data": records[0],
            "metadata": {
                "total_results": 1,
                # The same acronym exists in several Allen atlases, so the id
                # alone does not say which species or atlas it belongs to.
                "structure_graph": records[0]["structure_graph"],
            },
        }
