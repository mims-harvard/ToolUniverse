import json
from typing import Any, Dict
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tooluniverse.tool_registry import register_tool


class GDCMaintenance(RuntimeError):
    """GDC answered with its maintenance page rather than data.

    The API returns HTTP 503 and a 39 KB HTML page saying "The GDC is
    currently undergoing maintenance", including for /status. That is an
    announced, temporary window, and reporting it as "HTTP Error 503: Service
    Unavailable" reads like a transport fault the caller might retry around --
    they cannot, and they do not need to investigate anything.
    """


def _maintenance_error(error: HTTPError) -> "GDCMaintenance | None":
    """Recognise the maintenance page behind a 503."""
    if getattr(error, "code", None) != 503:
        return None
    try:
        body = error.read().decode("utf-8", errors="ignore")
    except Exception:  # noqa: BLE001 - never raise from an error path
        body = ""
    if "undergoing maintenance" not in body.lower():
        return None
    return GDCMaintenance(
        "The GDC is undergoing scheduled maintenance and its API is returning "
        "503 for every request, including /status. Nothing to configure or "
        "retry around; it comes back when they finish. Their status notice "
        "points at the GDC Help Desk."
    )


def _parse(body: bytes) -> Dict[str, Any]:
    """JSON, or {"raw": text} for the tables of /gene_expression."""
    text = body.decode("utf-8", errors="ignore")
    try:
        return json.loads(text)
    except ValueError:
        pass
    if text.lstrip()[:1] == "<":
        raise RuntimeError(
            "GDC sent a web page instead of data (often maintenance or a proxy "
            "login), so this says nothing about the query. Try again later."
        )
    return {"raw": text}


def _http_get(
    url: str,
    headers: Dict[str, str] | None = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    req = Request(url, headers=headers or {})
    try:
        with urlopen(req, timeout=timeout) as resp:
            data = resp.read()
    except HTTPError as error:
        maintenance = _maintenance_error(error)
        if maintenance is not None:
            raise maintenance from error
        raise
    return _parse(data)


def _http_post(
    url: str,
    payload: Dict[str, Any],
    headers: Dict[str, str] | None = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    """POST request helper for GDC API."""
    headers = headers or {}
    headers["Content-Type"] = "application/json"
    data = json.dumps(payload).encode("utf-8")
    req = Request(url, data=data, headers=headers, method="POST")
    try:
        with urlopen(req, timeout=timeout) as resp:
            response_data = resp.read()
    except HTTPError as error:
        maintenance = _maintenance_error(error)
        if maintenance is not None:
            raise maintenance from error
        raise
    return _parse(response_data)


def _in(field: str, *values: Any) -> Dict[str, Any]:
    return {"op": "in", "content": {"field": field, "value": list(values)}}


def _and(*conditions: Dict[str, Any]) -> Dict[str, Any]:
    return {"op": "and", "content": list(conditions)}


def _total(data: Dict[str, Any]) -> Any:
    """The number of records GDC says match, or None if it did not say."""
    inner = data.get("data") if isinstance(data, dict) else None
    pagination = inner.get("pagination") if isinstance(inner, dict) else None
    return pagination.get("total") if isinstance(pagination, dict) else None


def _exists(base: str, endpoint: str, field: str, value: str, timeout: int) -> bool:
    """False only when GDC answers that it has no such record."""
    query = {"filters": json.dumps(_in(field, value)), "size": 0}
    try:
        data = _http_get(f"{base}/{endpoint}?{urlencode(query)}", timeout=timeout)
    except Exception:  # noqa: BLE001 - unknown is not absent
        return True
    return _total(data) != 0


def _unknown_name(
    base: str, timeout: int, project_id: Any = None, gene: Any = None
) -> "str | None":
    """Why an answer is empty, when the project or gene does not exist.

    GDC answers an unknown project or gene with an empty list, which reads
    like "this cohort has no such data".
    """
    if project_id and not _exists(base, "projects", "project_id", project_id, timeout):
        return (
            f"GDC has no project '{project_id}'. List them with GDC_list_projects "
            "(e.g. 'TCGA-BRCA')."
        )
    if gene and not _exists(base, "genes", "symbol", gene, timeout):
        return (
            f"GDC has no gene with the symbol '{gene}'. Use the current HGNC symbol "
            "(e.g. 'ERBB2', not 'HER2')."
        )
    return None


def _facet(
    base: str, timeout: int, endpoint: str, field: str, filters: Any = None
) -> Dict[str, int]:
    """Number of records per value of a field.

    GDC leaves a filter on the counted field itself out of the count.
    """
    query: Dict[str, Any] = {"facets": field, "size": 0}
    if filters:
        query["filters"] = json.dumps(filters)
    data = _http_get(f"{base}/{endpoint}?{urlencode(query)}", timeout=timeout)
    facet = data["data"]["aggregations"][field]
    return {
        b["key"]: b["doc_count"] for b in facet["buckets"] if b["key"] != "_missing"
    }


@register_tool(
    "GDCCasesTool",
    config={
        "name": "GDC_search_cases",
        "type": "GDCCasesTool",
        "description": "Search NCI GDC cases via /cases",
        "parameter": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "GDC project identifier (e.g., 'TCGA-BRCA')",
                },
                "size": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Number of results (1–100)",
                },
                "offset": {
                    "type": "integer",
                    "default": 0,
                    "minimum": 0,
                    "description": "Offset for pagination (0-based)",
                },
            },
        },
        "settings": {"base_url": "https://api.gdc.cancer.gov", "timeout": 30},
    },
)
class GDCCasesTool:
    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://api.gdc.cancer.gov"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        query: Dict[str, Any] = {}
        if arguments.get("project_id"):
            # Build filters JSON for project_id
            filters = {
                "op": "=",
                "content": {
                    "field": "project.project_id",
                    "value": [arguments["project_id"]],
                },
            }
            query["filters"] = json.dumps(filters)
        if arguments.get("size") is not None:
            query["size"] = int(arguments["size"])
        if arguments.get("offset") is not None:
            query["from"] = int(arguments["offset"])

        url = f"{base}/cases?{urlencode(query)}"
        try:
            data = _http_get(
                url, headers={"Accept": "application/json"}, timeout=timeout
            )
            if _total(data) == 0:
                unknown = _unknown_name(base, timeout, arguments.get("project_id"))
                if unknown:
                    raise ValueError(unknown)
            return {
                "status": "success",
                "source": "GDC",
                "endpoint": "cases",
                "query": query,
                "data": data,
                "success": True,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "source": "GDC",
                "endpoint": "cases",
                "success": False,
            }


@register_tool(
    "GDCFilesTool",
    config={
        "name": "GDC_list_files",
        "type": "GDCFilesTool",
        "description": "List NCI GDC files via /files with optional data_type filter",
        "parameter": {
            "type": "object",
            "properties": {
                "data_type": {
                    "type": "string",
                    "description": "Data type filter (e.g., 'Gene Expression Quantification')",
                },
                "size": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Number of results (1–100)",
                },
                "offset": {
                    "type": "integer",
                    "default": 0,
                    "minimum": 0,
                    "description": "Offset for pagination (0-based)",
                },
            },
        },
        "settings": {"base_url": "https://api.gdc.cancer.gov", "timeout": 30},
    },
)
class GDCFilesTool:
    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://api.gdc.cancer.gov"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        query: Dict[str, Any] = {}
        if arguments.get("data_type"):
            filters = {
                "op": "=",
                "content": {
                    "field": "files.data_type",
                    "value": [arguments["data_type"]],
                },
            }
            query["filters"] = json.dumps(filters)
        if arguments.get("size") is not None:
            query["size"] = int(arguments["size"])
        if arguments.get("offset") is not None:
            query["from"] = int(arguments["offset"])

        url = f"{base}/files?{urlencode(query)}"
        try:
            data = _http_get(
                url, headers={"Accept": "application/json"}, timeout=timeout
            )
            if _total(data) == 0 and arguments.get("data_type"):
                known = _facet(base, timeout, "files", "data_type")
                raise ValueError(
                    f"GDC has no files of data_type '{arguments['data_type']}'. "
                    f"It has: {', '.join(sorted(known))}"
                )
            return {
                "status": "success",
                "source": "GDC",
                "endpoint": "files",
                "query": query,
                "data": data,
                "success": True,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "source": "GDC",
                "endpoint": "files",
                "success": False,
            }


@register_tool(
    "GDCProjectsTool",
    config={
        "name": "GDC_list_projects",
        "type": "GDCProjectsTool",
        "description": "List GDC projects (TCGA, TARGET, etc.) with summary statistics",
        "parameter": {
            "type": "object",
            "properties": {
                "program": {
                    "type": "string",
                    "description": "Filter by program (e.g., 'TCGA', 'TARGET')",
                },
                "size": {
                    "type": "integer",
                    "default": 20,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Number of results (1–100)",
                },
            },
        },
        "settings": {"base_url": "https://api.gdc.cancer.gov", "timeout": 30},
    },
)
class GDCProjectsTool:
    """List GDC projects including TCGA and TARGET cohorts."""

    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://api.gdc.cancer.gov"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        query: Dict[str, Any] = {
            "fields": "project_id,name,primary_site,disease_type,program.name,summary.case_count,summary.file_count",
        }

        if arguments.get("program"):
            filters = {
                "op": "=",
                "content": {
                    "field": "program.name",
                    # GDC spells every program in capitals and compares exactly.
                    "value": [str(arguments["program"]).strip().upper()],
                },
            }
            query["filters"] = json.dumps(filters)

        if arguments.get("size") is not None:
            query["size"] = int(arguments["size"])

        url = f"{base}/projects?{urlencode(query)}"
        try:
            data = _http_get(
                url, headers={"Accept": "application/json"}, timeout=timeout
            )
            return {
                "status": "success",
                "source": "GDC",
                "endpoint": "projects",
                "data": data,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "source": "GDC",
                "endpoint": "projects",
            }


@register_tool(
    "GDCSSMTool",
    config={
        "name": "GDC_get_ssm_by_gene",
        "type": "GDCSSMTool",
        "description": "Get somatic mutations (SSMs) for a gene across TCGA/GDC projects",
        "parameter": {
            "type": "object",
            "properties": {
                "gene_symbol": {
                    "type": "string",
                    "description": "Gene symbol (e.g., 'TP53', 'EGFR', 'BRAF')",
                },
                "project_id": {
                    "type": "string",
                    "description": "Optional: Filter by project (e.g., 'TCGA-BRCA')",
                },
                "size": {
                    "type": "integer",
                    "default": 20,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Number of results (1–100)",
                },
            },
            "required": ["gene_symbol"],
        },
        "settings": {"base_url": "https://api.gdc.cancer.gov", "timeout": 30},
    },
)
class GDCSSMTool:
    """Query somatic mutations from GDC/TCGA."""

    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://api.gdc.cancer.gov"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        gene_symbol = arguments.get("gene_symbol")
        if not gene_symbol:
            return {"status": "error", "error": "gene_symbol parameter is required"}

        # Build filters
        filter_content = [
            {
                "op": "in",
                "content": {
                    "field": "consequence.transcript.gene.symbol",
                    "value": [gene_symbol],
                },
            }
        ]

        if arguments.get("project_id"):
            filter_content.append(
                {
                    "op": "=",
                    "content": {
                        "field": "cases.project.project_id",
                        "value": [arguments["project_id"]],
                    },
                }
            )

        filters = {"op": "and", "content": filter_content}

        query = {
            "filters": json.dumps(filters),
            "fields": "ssm_id,genomic_dna_change,mutation_type,consequence.transcript.gene.symbol,consequence.transcript.aa_change,consequence.transcript.consequence_type",
            "size": arguments.get("size", 20),
        }

        url = f"{base}/ssms?{urlencode(query)}"
        try:
            data = _http_get(
                url, headers={"Accept": "application/json"}, timeout=timeout
            )
            if _total(data) == 0:
                unknown = _unknown_name(
                    base, timeout, arguments.get("project_id"), gene_symbol
                )
                if unknown:
                    raise ValueError(unknown)
            return {
                "status": "success",
                "source": "GDC",
                "endpoint": "ssms",
                "gene": gene_symbol,
                "data": data,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "source": "GDC",
                "endpoint": "ssms",
            }


@register_tool(
    "GDCGeneExpressionTool",
    config={
        "name": "GDC_get_gene_expression",
        "type": "GDCGeneExpressionTool",
        "description": "Query gene expression data availability from GDC/TCGA",
        "parameter": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "GDC project (e.g., 'TCGA-BRCA', 'TCGA-LUAD')",
                },
                "gene_id": {
                    "type": "string",
                    "description": "Ensembl gene ID (e.g., 'ENSG00000141510' for TP53)",
                },
                "size": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Number of results",
                },
            },
            "required": ["project_id"],
        },
        "settings": {"base_url": "https://api.gdc.cancer.gov", "timeout": 30},
    },
)
class GDCGeneExpressionTool:
    """Query gene expression files from GDC, and a gene's value in every case."""

    @staticmethod
    def _values(base, timeout, project_id, gene, limit) -> Dict[str, Any]:
        """One gene's expression across the project (/gene_expression/values)."""
        if gene.upper().startswith("ENSG"):
            condition = _in("gene_id", gene.upper().split(".")[0])
        else:
            condition = _in("symbol", gene)
        query = {"filters": json.dumps(condition), "fields": "gene_id,symbol"}
        hits = _http_get(f"{base}/genes?{urlencode(query)}", timeout=timeout)
        hits = hits.get("data", {}).get("hits") or []
        if not hits:
            raise ValueError(
                f"GDC has no gene '{gene}'. Pass an Ensembl gene ID or an HGNC symbol."
            )
        gene_id = hits[0]["gene_id"]
        table = _http_post(
            f"{base}/gene_expression/values",
            {
                "case_filters": _in("cases.project.project_id", project_id),
                "gene_ids": [gene_id],
                "tsv_units": "uqfpkm",
                "format": "tsv",
            },
            timeout=max(timeout, 60),
        ).get("raw", "")
        lines = [line.split("\t") for line in table.strip().splitlines()]
        row = next((line for line in lines[1:] if line[0] == gene_id), None)
        if row is None:
            raise ValueError(
                f"GDC has no expression values for {gene} in {project_id}."
            )
        values = [
            {"case_id": case, "value": float(value)}
            for case, value in zip(lines[0][1:], row[1:])
            if value not in ("", "NaN", "nan")
        ]
        numbers = sorted(v["value"] for v in values)
        n = len(numbers)
        summary = {}
        if n:
            middle = numbers[(n - 1) // 2 : n // 2 + 1]
            summary = {
                "median": round(sum(middle) / len(middle), 4),
                "mean": round(sum(numbers) / n, 4),
                "min": numbers[0],
                "max": numbers[-1],
            }
        return {
            "gene_id": gene_id,
            "gene_symbol": hits[0].get("symbol"),
            "unit": "upper-quartile normalised FPKM (UQ-FPKM), not log-transformed",
            "cases_with_values": n,
            **summary,
            "values": values[:limit],
            "truncated": n > limit,
            **(
                {"note": f"{limit} of {n} cases listed; pass max_cases={n} for all."}
                if n > limit
                else {}
            ),
        }

    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://api.gdc.cancer.gov"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        project_id = arguments.get("project_id")
        if not project_id:
            return {"status": "error", "error": "project_id parameter is required"}

        # Build filters for gene expression files
        filters = {
            "op": "and",
            "content": [
                {
                    "op": "=",
                    "content": {
                        "field": "cases.project.project_id",
                        "value": [project_id],
                    },
                },
                {
                    "op": "=",
                    "content": {
                        "field": "data_type",
                        "value": ["Gene Expression Quantification"],
                    },
                },
                {
                    "op": "=",
                    "content": {
                        "field": "experimental_strategy",
                        "value": ["RNA-Seq"],
                    },
                },
            ],
        }

        query = {
            "filters": json.dumps(filters),
            "fields": "file_id,file_name,data_type,experimental_strategy,analysis.workflow_type,cases.case_id,cases.submitter_id,cases.samples.sample_type",
            "size": arguments.get("size", 10),
        }

        url = f"{base}/files?{urlencode(query)}"
        try:
            data = _http_get(
                url, headers={"Accept": "application/json"}, timeout=timeout
            )
            if _total(data) == 0:
                unknown = _unknown_name(base, timeout, project_id)
                if unknown:
                    raise ValueError(unknown)
            result = {
                "status": "success",
                "source": "GDC",
                "endpoint": "gene_expression",
                "project": project_id,
                "data": data,
            }
            gene = arguments.get("gene_id") or arguments.get("gene_symbol")
            if gene:
                limit = max(1, min(int(arguments.get("max_cases") or 100), 2000))
                result["gene_expression"] = self._values(
                    base, timeout, project_id, str(gene).strip(), limit
                )
            return result
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "source": "GDC",
            }


@register_tool(
    "GDCCNVTool",
    config={
        "name": "GDC_get_cnv_data",
        "type": "GDCCNVTool",
        "description": "Query copy number variation (CNV) data from GDC/TCGA",
        "parameter": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "GDC project (e.g., 'TCGA-BRCA')",
                },
                "gene_symbol": {
                    "type": "string",
                    "description": "Optional: Gene symbol to filter CNVs",
                },
                "size": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Number of results",
                },
            },
            "required": ["project_id"],
        },
        "settings": {"base_url": "https://api.gdc.cancer.gov", "timeout": 30},
    },
)
class GDCCNVTool:
    """Query copy number files from GDC, and how often one gene is altered."""

    @staticmethod
    def _gene_cnv(base, timeout, project_id, gene) -> Dict[str, Any]:
        """Cases of the project in which the gene is amplified, gained or lost."""
        filters = _and(
            _in("cnv.consequence.gene.symbol", gene),
            _in("case.project.project_id", project_id),
        )
        cases: Dict[str, set] = {}
        start = 0
        while True:
            query = {
                "filters": json.dumps(filters),
                "fields": "cnv.cnv_change_5_category,cnv.cnv_change,case.case_id",
                "size": 5000,
                "from": start,
            }
            page = _http_get(
                f"{base}/cnv_occurrences?{urlencode(query)}", timeout=max(timeout, 60)
            )
            hits = page.get("data", {}).get("hits") or []
            for hit in hits:
                cnv = hit.get("cnv") or {}
                change = cnv.get("cnv_change_5_category") or cnv.get("cnv_change")
                cases.setdefault(change, set()).add(
                    (hit.get("case") or {}).get("case_id")
                )
            start += len(hits)
            if not hits or start >= (_total(page) or 0):
                break
        if not cases:
            unknown = _unknown_name(base, timeout, project_id, gene)
            if unknown:
                raise ValueError(unknown)
        query = {
            "filters": json.dumps(
                _and(
                    _in("project.project_id", project_id),
                    _in("files.data_type", "Gene Level Copy Number"),
                )
            ),
            "size": 0,
        }
        tested_n = _total(
            _http_get(f"{base}/cases?{urlencode(query)}", timeout=timeout)
        )
        return {
            "gene_symbol": gene,
            "cases_with_gene_level_copy_number": tested_n,
            "changes": [
                {
                    "change": change,
                    "case_count": len(ids),
                    "frequency": round(len(ids) / tested_n, 4) if tested_n else None,
                }
                for change, ids in sorted(cases.items(), key=lambda kv: -len(kv[1]))
            ],
            "note": (
                "Amplification and Homozygous Deletion are the strong changes; Gain "
                "and Loss are one or a few copies and are often whole-arm events."
            ),
        }

    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://api.gdc.cancer.gov"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        project_id = arguments.get("project_id")
        if not project_id:
            return {"status": "error", "error": "project_id parameter is required"}

        # Build filters for CNV files
        filters = {
            "op": "and",
            "content": [
                {
                    "op": "=",
                    "content": {
                        "field": "cases.project.project_id",
                        "value": [project_id],
                    },
                },
                {
                    "op": "in",
                    "content": {
                        "field": "data_type",
                        "value": ["Copy Number Segment", "Gene Level Copy Number"],
                    },
                },
            ],
        }

        query = {
            "filters": json.dumps(filters),
            "fields": "file_id,file_name,data_type,experimental_strategy,analysis.workflow_type,cases.case_id,cases.submitter_id",
            "size": arguments.get("size", 10),
        }

        url = f"{base}/files?{urlencode(query)}"
        try:
            data = _http_get(
                url, headers={"Accept": "application/json"}, timeout=timeout
            )
            gene = arguments.get("gene_symbol")
            if _total(data) == 0:
                unknown = _unknown_name(base, timeout, project_id)
                if unknown:
                    raise ValueError(unknown)
            result = {
                "status": "success",
                "source": "GDC",
                "endpoint": "cnv",
                "project": project_id,
                "data": data,
            }
            if gene:
                result["gene_cnv"] = self._gene_cnv(base, timeout, project_id, gene)
            return result
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "source": "GDC",
            }


@register_tool(
    "GDCMutationFrequencyTool",
    config={
        "name": "GDC_get_mutation_frequency",
        "type": "GDCMutationFrequencyTool",
        "description": (
            "Get pan-cancer mutation frequency statistics for a gene across all TCGA projects. "
            "Returns overall and per-project mutation rates. Note: this tool is pan-cancer only "
            "and does not support filtering by cancer type."
        ),
        "parameter": {
            "type": "object",
            "properties": {
                "gene_symbol": {
                    "type": "string",
                    "description": "Gene symbol (e.g., 'TP53', 'KRAS')",
                },
                "gene": {
                    "type": "string",
                    "description": "Gene symbol alias — alternative to gene_symbol",
                },
            },
            "required": [],
        },
        "settings": {"base_url": "https://api.gdc.cancer.gov", "timeout": 30},
    },
)
class GDCMutationFrequencyTool:
    """Get mutation frequency for a gene across cancer types."""

    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://api.gdc.cancer.gov"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        gene_symbol = arguments.get("gene_symbol") or arguments.get("gene")
        if not gene_symbol:
            return {"status": "error", "error": "gene_symbol parameter is required"}

        # Step 1: Get gene metadata
        gene_filters = json.dumps(
            {"op": "=", "content": {"field": "symbol", "value": [gene_symbol]}}
        )
        gene_url = f"{base}/genes?{urlencode({'filters': gene_filters, 'fields': 'symbol,name,gene_id,biotype,description,is_cancer_gene_census'})}"

        gene_info = {}
        try:
            gene_data = _http_get(
                gene_url, headers={"Accept": "application/json"}, timeout=timeout
            )
            hits = gene_data.get("data", {}).get("hits", [])
            if hits:
                gene_info = hits[0]
        except Exception:
            pass

        # Step 2: Get SSM occurrence count via /ssm_occurrences with gene filter + project facet
        # Feature-81A-003: /ssm_occurrences requires the nested "ssm." prefix;
        # /ssms uses "consequence.transcript.gene.symbol" directly.
        ssm_filters = json.dumps(
            {
                "op": "in",
                "content": {
                    "field": "ssm.consequence.transcript.gene.symbol",
                    "value": [gene_symbol],
                },
            }
        )
        # Feature-83A-004: /ssm_occurrences does not support facets on
        # cases.project.project_id (returns warnings and empty aggregations).
        # Use size=0 for a count-only query.
        ssm_query = {"filters": ssm_filters, "size": 0}
        ssm_url = f"{base}/ssm_occurrences?{urlencode(ssm_query)}"

        try:
            ssm_data = _http_get(
                ssm_url, headers={"Accept": "application/json"}, timeout=timeout
            )
            pagination = ssm_data.get("data", {}).get("pagination", {})
            total_ssm_occurrences = pagination.get("total", 0)
            if not total_ssm_occurrences and not gene_info:
                unknown = _unknown_name(base, timeout, gene=gene_symbol)
                if unknown:
                    raise ValueError(unknown)

            return {
                "status": "success",
                "source": "GDC",
                "gene": gene_symbol,
                "data": {
                    "gene_info": gene_info,
                    "total_ssm_occurrences": total_ssm_occurrences,
                    "is_cancer_gene_census": gene_info.get(
                        "is_cancer_gene_census", None
                    ),
                },
            }
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "source": "GDC",
            }


@register_tool(
    "GDCMutationFreqByProjectTool",
    config={
        "name": "GDC_get_mutation_frequency_by_project",
        "type": "GDCMutationFreqByProjectTool",
        "description": (
            "Get per-project (per-cancer-type) somatic mutation frequency for a gene from NCI GDC. "
            "For each TCGA/GDC project, returns the numerator (mutated case count) AND denominator "
            "(total case count), enabling true per-cancer mutation rates. "
            "Answers 'In which cancer types is this gene most frequently mutated?'"
        ),
        "parameter": {
            "type": "object",
            "properties": {
                "gene_symbol": {
                    "type": "string",
                    "description": "Gene symbol (e.g., 'KRAS', 'TP53', 'EGFR')",
                },
                "gene": {
                    "type": "string",
                    "description": "Gene symbol alias — alternative to gene_symbol",
                },
                "size": {
                    "type": "integer",
                    "default": 100,
                    "minimum": 1,
                    "maximum": 200,
                    "description": "Maximum number of projects to return (default 100)",
                },
                "offset": {
                    "type": "integer",
                    "default": 0,
                    "minimum": 0,
                    "description": "Zero-based project offset for retrieving later ranked projects",
                },
            },
            "required": [],
        },
        "settings": {"base_url": "https://api.gdc.cancer.gov", "timeout": 30},
    },
)
class GDCMutationFreqByProjectTool:
    """Per-project somatic mutation frequency (mutated cases / total cases) for a gene."""

    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    # Fix-Round3-001: the /analysis/mutated_cases_count_by_project endpoint's
    # bucket `doc_count` (and its identical sibling
    # `case_summary.case_with_ssm.doc_count`) counts SSM-*occurrence* records,
    # not distinct cases. A case with more than one sequenced sample/aliquot
    # (or more than one distinct SSM in the gene) is counted once per
    # occurrence record, so `doc_count` can wildly overstate the number of
    # mutated cases. Confirmed against ground truth: for gene_symbol=KRAS in
    # project TCGA-TGCT, the old endpoint reported mutated=255/total=263
    # (97%), but a per-case dedup against /ssm_occurrences shows only 13
    # distinct cases (~5%) — a ~20x inflation. We now derive the numerator
    # ourselves by paginating raw occurrence records and counting distinct
    # `case.case_id` values per project, instead of trusting GDC's
    # pre-aggregated (and here, mislabeled) bucket count.
    _MAX_OCCURRENCES = 50000  # safety cap for extremely high-mutation-burden genes
    _PAGE_SIZE = 10000

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://api.gdc.cancer.gov"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        gene_symbol = arguments.get("gene_symbol") or arguments.get("gene")
        if not gene_symbol:
            return {
                "status": "error",
                "error": "gene_symbol parameter is required",
                "source": "GDC",
            }

        size = arguments.get("size", 100)
        try:
            size = max(1, min(int(size), 200))
        except (TypeError, ValueError):
            size = 100
        offset = arguments.get("offset", 0)
        try:
            offset = max(0, int(offset))
        except (TypeError, ValueError):
            offset = 0

        occ_filters = json.dumps(
            {
                "op": "in",
                "content": {"field": "genes.symbol", "value": [gene_symbol]},
            }
        )

        cases_by_project: Dict[str, set] = {}
        fetched = 0
        total_available = 0
        while True:
            occ_query = {
                "filters": occ_filters,
                "fields": "case.case_id,case.project.project_id",
                "size": self._PAGE_SIZE,
                "from": fetched,
            }
            occ_url = f"{base}/ssm_occurrences?{urlencode(occ_query)}"
            try:
                occ_raw = _http_get(
                    occ_url, headers={"Accept": "application/json"}, timeout=timeout
                )
            except Exception as e:
                return {
                    "status": "error",
                    "error": str(e),
                    "source": "GDC",
                    "endpoint": "ssm_occurrences",
                }

            hits = occ_raw.get("data", {}).get("hits", []) or []
            if fetched == 0:
                total_available = (
                    occ_raw.get("data", {})
                    .get("pagination", {})
                    .get("total", len(hits))
                )

            for hit in hits:
                case = hit.get("case", {}) or {}
                case_id = case.get("case_id")
                project_id = (case.get("project", {}) or {}).get("project_id")
                if not case_id or not project_id:
                    continue
                cases_by_project.setdefault(project_id, set()).add(case_id)

            fetched += len(hits)
            if (
                not hits
                or fetched >= total_available
                or fetched >= self._MAX_OCCURRENCES
            ):
                break

        truncated = fetched < total_available

        # Fix-R4A-002 (still valid): the analysis endpoint's nested
        # `case_summary.doc_count` is NOT the project's total case count
        # (confirmed against the raw API and cross-checked with
        # GDC_search_cases/GDC_list_projects, e.g. it reports 2282 for
        # TCGA-COAD when the real total is 461). Fetch true per-project
        # totals from the /projects endpoint's `summary.case_count` field
        # instead, the same field GDC_list_projects uses.
        project_ids = list(cases_by_project.keys())
        true_totals: Dict[str, int] = {}
        if project_ids:
            proj_filters = json.dumps(
                {
                    "op": "in",
                    "content": {"field": "project_id", "value": project_ids},
                }
            )
            proj_query = {
                "filters": proj_filters,
                "fields": "project_id,summary.case_count",
                "size": len(project_ids),
            }
            proj_url = f"{base}/projects?{urlencode(proj_query)}"
            try:
                proj_raw = _http_get(
                    proj_url, headers={"Accept": "application/json"}, timeout=timeout
                )
                for hit in proj_raw.get("data", {}).get("hits", []) or []:
                    pid = hit.get("project_id")
                    count = (hit.get("summary") or {}).get("case_count")
                    if pid and count is not None:
                        true_totals[pid] = count
            except Exception:
                pass  # projects with no entry in true_totals are dropped below

        if not cases_by_project:
            unknown = _unknown_name(base, timeout, gene=gene_symbol)
            if unknown:
                return {"status": "error", "error": unknown, "source": "GDC"}

        # Only a sequenced case can be found mutated. TCGA-OV has 608 cases and
        # somatic calls for 419: over all cases TP53 is mutated in 60%, over the
        # sequenced ones in 88%.
        sequenced: Dict[str, int] = {}
        if true_totals:
            try:
                sequenced = _facet(
                    base,
                    timeout,
                    "cases",
                    "project.project_id",
                    _in("files.data_type", "Masked Somatic Mutation"),
                )
            except Exception:  # noqa: BLE001 - disclosed per project below
                pass

        projects = []
        for project_id, case_ids in cases_by_project.items():
            total = true_totals.get(project_id)
            mutated = len(case_ids)
            if not total:
                continue  # can't compute a meaningful frequency without a real denominator
            tested = sequenced.get(project_id)
            if tested is not None and tested < mutated:
                tested = None
            projects.append(
                {
                    "project_id": project_id,
                    "mutated_case_count": mutated,
                    "sequenced_case_count": tested,
                    "total_case_count": total,
                    "frequency": round(mutated / (tested or total), 4),
                    "frequency_denominator": (
                        "sequenced_case_count" if tested else "total_case_count"
                    ),
                }
            )

        # Sort by mutation frequency (descending), then by mutated count.
        projects.sort(
            key=lambda p: (
                p["frequency"] if p["frequency"] is not None else -1,
                p["mutated_case_count"],
            ),
            reverse=True,
        )

        total_mutated = sum(p["mutated_case_count"] for p in projects)
        total_cases = sum(p["total_case_count"] for p in projects)

        returned_projects = projects[offset : offset + size]
        next_offset = offset + len(returned_projects)
        result = {
            "status": "success",
            "source": "GDC",
            "endpoint": "ssm_occurrences",
            "data": {
                "gene": gene_symbol,
                "project_count": len(projects),
                "total_mutated_cases": total_mutated,
                "total_cases": total_cases,
                "total_sequenced_cases": sum(
                    p["sequenced_case_count"] or 0 for p in projects
                ),
                "sequenced_projects_without_mutation": sorted(
                    set(sequenced) - set(cases_by_project)
                ),
                "projects": returned_projects,
                "returned_project_count": len(returned_projects),
                "offset": offset,
                "limit": size,
                "has_more": next_offset < len(projects),
                "next_offset": next_offset if next_offset < len(projects) else None,
            },
        }
        if any(p["sequenced_case_count"] is None for p in projects):
            result["data"]["frequency_note"] = (
                "Where sequenced_case_count is null the number of sequenced cases "
                "could not be read, so the frequency is over all cases and is a "
                "lower bound."
            )
        if truncated:
            result["data"]["note"] = (
                f"gene has more than {self._MAX_OCCURRENCES} SSM occurrence "
                "records; results are based on the first "
                f"{self._MAX_OCCURRENCES} fetched and may undercount "
                "high-mutation-burden projects."
            )
        return result


@register_tool(
    "GDCClinicalDataTool",
    config={
        "name": "GDC_get_clinical_data",
        "type": "GDCClinicalDataTool",
        "description": (
            "Get detailed clinical data for cancer cases from NCI GDC/TCGA. "
            "Returns demographics (gender, race, vital_status, age_at_index), "
            "diagnoses (primary_diagnosis, tumor_stage, age_at_diagnosis, days_to_last_follow_up), "
            "and treatments (therapeutic_agents, treatment_type). "
            "Filter by project, primary_site, disease_type, or vital_status."
        ),
        "parameter": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "GDC project identifier (e.g., 'TCGA-BRCA', 'TCGA-LUAD', 'TARGET-AML')",
                },
                "primary_site": {
                    "type": "string",
                    "description": "Primary anatomical site (e.g., 'Breast', 'Lung', 'Brain')",
                },
                "disease_type": {
                    "type": "string",
                    "description": "Disease type filter (e.g., 'Ductal and Lobular Neoplasms')",
                },
                "vital_status": {
                    "type": "string",
                    "description": "Vital status filter: 'Alive' or 'Dead'",
                    "enum": ["Alive", "Dead"],
                },
                "gender": {
                    "type": "string",
                    "description": "Gender filter: 'female' or 'male'",
                    "enum": ["female", "male"],
                },
                "size": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Number of cases to return (1-100)",
                },
                "offset": {
                    "type": "integer",
                    "default": 0,
                    "minimum": 0,
                    "description": "Pagination offset (0-based)",
                },
            },
        },
        "settings": {"base_url": "https://api.gdc.cancer.gov", "timeout": 30},
    },
)
class GDCClinicalDataTool:
    """Get detailed clinical data for GDC/TCGA cancer cases."""

    _CLINICAL_FIELDS = ",".join(
        [
            "case_id",
            "submitter_id",
            "project.project_id",
            "project.name",
            "primary_site",
            "disease_type",
        ]
    )

    _FILTER_MAP = {
        "project_id": "project.project_id",
        "primary_site": "primary_site",
        "disease_type": "disease_type",
        "vital_status": "demographic.vital_status",
        # GDC renamed the demographic field `gender` to `sex_at_birth`
        # (Data Release >= 40). Filtering on `demographic.gender` now matches
        # nothing and returns an empty cohort with status success -- a silently
        # wrong answer -- so the `gender` parameter is mapped to the live field.
        "gender": "demographic.sex_at_birth",
    }

    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    @staticmethod
    def _vocabulary(base, timeout, field, value) -> list:
        """GDC's own values for a word: 'Lung' is 'Bronchus and lung' there."""
        try:
            known = list(_facet(base, timeout, "cases", field))
        except Exception:  # noqa: BLE001 - then ask with the word as given
            return [value]
        word = value.strip().lower()
        same = [k for k in known if k.lower() == word]
        if same:
            return same
        part = sorted(k for k in known if word and word in k.lower())
        if part:
            return part
        raise ValueError(
            f"GDC has no {field} like '{value}'. It has: {'; '.join(sorted(known))}"
        )

    @staticmethod
    def _follow_up(follow_ups: list) -> Dict[str, Any]:
        """What GDC moved from the diagnosis to the follow-up records."""
        days = [
            f["days_to_follow_up"]
            for f in follow_ups
            if f.get("days_to_follow_up") is not None
        ]
        recurrence = [
            f["days_to_recurrence"]
            for f in follow_ups
            if f.get("days_to_recurrence") is not None
        ]
        flags = {
            str(f["progression_or_recurrence"]).lower()
            for f in follow_ups
            if f.get("progression_or_recurrence")
        }
        responses = [
            (f.get("days_to_follow_up") or 0, f["disease_response"])
            for f in follow_ups
            if f.get("disease_response")
        ]
        return {
            "days_to_last_follow_up": max(days) if days else None,
            "progression_or_recurrence": next(
                (v for v in ("yes", "no", "unknown", "not reported") if v in flags),
                None,
            ),
            "days_to_recurrence": min(recurrence) if recurrence else None,
            "last_known_disease_status": max(responses)[1] if responses else None,
        }

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://api.gdc.cancer.gov"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        conditions = []
        matched: Dict[str, Any] = {}
        for param, field in self._FILTER_MAP.items():
            value = arguments.get(param)
            if not value:
                continue
            values = [value]
            if param in ("primary_site", "disease_type"):
                try:
                    values = self._vocabulary(base, timeout, field, str(value))
                except ValueError as e:
                    return {"status": "error", "error": str(e)}
                if [v.lower() for v in values] != [str(value).lower()]:
                    matched[param] = values
            conditions.append(_in(field, *values))

        query: Dict[str, Any] = {
            "fields": self._CLINICAL_FIELDS,
            # Treatments belong to a diagnosis; GDC refuses `treatments` here and
            # answers without them.
            "expand": "diagnoses,diagnoses.treatments,demographic,follow_ups",
            "size": min(
                int(arguments.get("size") or arguments.get("limit") or 10), 100
            ),
            "from": int(arguments.get("offset", 0)),
        }

        if conditions:
            if len(conditions) == 1:
                query["filters"] = json.dumps(conditions[0])
            else:
                query["filters"] = json.dumps({"op": "and", "content": conditions})

        url = f"{base}/cases?{urlencode(query)}"
        try:
            raw = _http_get(
                url, headers={"Accept": "application/json"}, timeout=timeout
            )
            hits = raw.get("data", {}).get("hits", [])
            pagination = raw.get("data", {}).get("pagination", {})
            if pagination.get("total") == 0:
                unknown = _unknown_name(base, timeout, arguments.get("project_id"))
                if unknown:
                    return {"status": "error", "error": unknown}

            cases = []
            for hit in hits:
                demo = hit.get("demographic", {}) or {}
                diagnoses_raw = hit.get("diagnoses", []) or []
                treatments_raw = [
                    tx for dx in diagnoses_raw for tx in dx.get("treatments") or []
                ]
                follow_up = self._follow_up(hit.get("follow_ups") or [])
                project = hit.get("project", {}) or {}

                case_record = {
                    "case_id": hit.get("case_id"),
                    "submitter_id": hit.get("submitter_id"),
                    "project_id": project.get("project_id"),
                    "project_name": project.get("name"),
                    "primary_site": hit.get("primary_site"),
                    "disease_type": hit.get("disease_type"),
                    # GDC renamed `gender` to `sex_at_birth`; read the live
                    # field and keep the `gender` key the description promises
                    # populated from it (falling back to a legacy `gender` if
                    # an older record still carries one).
                    "sex_at_birth": demo.get("sex_at_birth"),
                    "gender": demo.get("sex_at_birth") or demo.get("gender"),
                    "race": demo.get("race"),
                    "ethnicity": demo.get("ethnicity"),
                    "vital_status": demo.get("vital_status"),
                    "age_at_index": demo.get("age_at_index"),
                    "days_to_birth": demo.get("days_to_birth"),
                    "days_to_death": demo.get("days_to_death"),
                    "year_of_birth": demo.get("year_of_birth"),
                    "year_of_death": demo.get("year_of_death"),
                    # From the follow-up records, where GDC keeps them now; the
                    # diagnosis fields of the same names are mostly empty.
                    **follow_up,
                    "diagnoses": [
                        {
                            "primary_diagnosis": dx.get("primary_diagnosis"),
                            "age_at_diagnosis": dx.get("age_at_diagnosis"),
                            "tumor_stage": dx.get("ajcc_pathologic_stage"),
                            # AJCC TNM components: the composite stage above is
                            # derived from these, and they are the substance of
                            # "detailed clinical data" for a cancer case.
                            "ajcc_pathologic_t": dx.get("ajcc_pathologic_t"),
                            "ajcc_pathologic_n": dx.get("ajcc_pathologic_n"),
                            "ajcc_pathologic_m": dx.get("ajcc_pathologic_m"),
                            "ajcc_staging_system_edition": dx.get(
                                "ajcc_staging_system_edition"
                            ),
                            "ajcc_clinical_stage": dx.get("ajcc_clinical_stage"),
                            # Gynaecological tumours and lymphomas have no AJCC
                            # stage in GDC but one of these.
                            "figo_stage": dx.get("figo_stage"),
                            "ann_arbor_clinical_stage": dx.get(
                                "ann_arbor_clinical_stage"
                            ),
                            "tumor_grade": dx.get("tumor_grade"),
                            "morphology": dx.get("morphology"),
                            "tissue_or_organ_of_origin": dx.get(
                                "tissue_or_organ_of_origin"
                            ),
                            "site_of_resection_or_biopsy": dx.get(
                                "site_of_resection_or_biopsy"
                            ),
                            "days_to_last_follow_up": dx.get("days_to_last_follow_up"),
                            "classification_of_tumor": dx.get(
                                "classification_of_tumor"
                            ),
                            # Disease course and history.
                            "prior_malignancy": dx.get("prior_malignancy"),
                            "synchronous_malignancy": dx.get("synchronous_malignancy"),
                            "prior_treatment": dx.get("prior_treatment"),
                            "progression_or_recurrence": dx.get(
                                "progression_or_recurrence"
                            ),
                            "last_known_disease_status": dx.get(
                                "last_known_disease_status"
                            ),
                            "days_to_recurrence": dx.get("days_to_recurrence"),
                            "icd_10_code": dx.get("icd_10_code"),
                            "year_of_diagnosis": dx.get("year_of_diagnosis"),
                        }
                        for dx in diagnoses_raw
                    ],
                    "treatments": [
                        {
                            "treatment_type": tx.get("treatment_type"),
                            "therapeutic_agents": tx.get("therapeutic_agents"),
                            "treatment_or_therapy": tx.get("treatment_or_therapy"),
                            "days_to_treatment_start": tx.get(
                                "days_to_treatment_start"
                            ),
                            "days_to_treatment_end": tx.get("days_to_treatment_end"),
                            "treatment_intent_type": tx.get("treatment_intent_type"),
                            "treatment_outcome": tx.get("treatment_outcome"),
                        }
                        for tx in treatments_raw
                    ],
                }
                cases.append(case_record)

            return {
                "status": "success",
                "data": {
                    "cases": cases,
                    "pagination": {
                        "total": pagination.get("total", 0),
                        "count": pagination.get("count", 0),
                        "page": pagination.get("page", 0),
                        "pages": pagination.get("pages", 0),
                    },
                    **({"filter_values_used": matched} if matched else {}),
                },
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}


@register_tool(
    "GDCSurvivalTool",
    config={
        "name": "GDC_get_survival",
        "type": "GDCSurvivalTool",
        "description": (
            "Get Kaplan-Meier survival data for a GDC/TCGA cancer cohort. "
            "Returns time-to-event data with censoring status and survival estimates "
            "for each patient. Filter by project and optionally by gene mutation status. "
            "Use for overall survival analysis of TCGA cancer types."
        ),
        "parameter": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "GDC project identifier (e.g., 'TCGA-BRCA', 'TCGA-LUAD', 'TCGA-GBM')",
                },
                "gene_symbol": {
                    "type": "string",
                    "description": "Optional: gene symbol to filter cases with mutations in this gene (e.g., 'TP53', 'KRAS')",
                },
                "limit": {
                    "type": "integer",
                    "default": 50,
                    "minimum": 1,
                    "maximum": 1000,
                    "description": "Maximum donors to return from the requested page (default 50)",
                },
                "offset": {
                    "type": "integer",
                    "default": 0,
                    "minimum": 0,
                    "description": "Zero-based donor offset for retrieving later pages",
                },
            },
            "required": ["project_id"],
        },
        "settings": {"base_url": "https://api.gdc.cancer.gov", "timeout": 30},
    },
)
class GDCSurvivalTool:
    """Get Kaplan-Meier survival data for GDC/TCGA cohorts."""

    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://api.gdc.cancer.gov"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        project_id = arguments.get("project_id")
        if not project_id:
            return {"status": "error", "error": "project_id parameter is required"}

        # Build filter for project
        conditions = [
            {
                "op": "=",
                "content": {
                    "field": "project.project_id",
                    "value": project_id,
                },
            }
        ]

        gene_symbol = arguments.get("gene_symbol")
        try:
            limit = max(1, min(int(arguments.get("limit", 50)), 1000))
        except (TypeError, ValueError):
            limit = 50
        try:
            offset = max(0, int(arguments.get("offset", 0)))
        except (TypeError, ValueError):
            offset = 0
        if gene_symbol:
            conditions.append(
                {
                    "op": "in",
                    "content": {
                        "field": "gene.symbol",
                        "value": [gene_symbol],
                    },
                }
            )
            # gene.symbol alone also takes cases whose only change is a gained or
            # lost copy (TP53 in TCGA-OV: 479 cases instead of 363).
            conditions.append(
                {
                    "op": "NOT",
                    "content": {
                        "field": "gene.ssm.observation.observation_id",
                        "value": "MISSING",
                    },
                }
            )

        if len(conditions) == 1:
            filters = conditions[0]
        else:
            filters = {"op": "and", "content": conditions}

        query = {"filters": json.dumps(filters)}
        url = f"{base}/analysis/survival?{urlencode(query)}"

        try:
            raw = _http_get(
                url, headers={"Accept": "application/json"}, timeout=timeout
            )
            results = raw.get("results", [])
            if not results or not results[0].get("donors"):
                unknown = _unknown_name(base, timeout, project_id, gene_symbol)
                if unknown:
                    return {"status": "error", "error": unknown}
                return {
                    "status": "success",
                    "data": {
                        "project_id": project_id,
                        "gene_symbol": gene_symbol,
                        "total_donors": 0,
                        "donors": [],
                    },
                }

            donors = results[0].get("donors", [])
            # Summarize survival statistics
            alive_count = sum(1 for d in donors if d.get("censored"))
            dead_count = len(donors) - alive_count
            times = [d.get("time", 0) for d in donors]
            max_time = max(times) if times else 0
            median_time = sorted(times)[len(times) // 2] if times else 0
            # First time at which the Kaplan-Meier estimate is 0.5 or less.
            median_survival = min(
                (
                    d["time"]
                    for d in donors
                    if d.get("survivalEstimate") is not None
                    and d["survivalEstimate"] <= 0.5
                    and not d.get("censored")
                ),
                default=None,
            )
            returned_donors = donors[offset : offset + limit]
            next_offset = offset + len(returned_donors)

            return {
                "status": "success",
                "data": {
                    "project_id": project_id,
                    "gene_symbol": gene_symbol,
                    "total_donors": len(donors),
                    "alive_censored": alive_count,
                    "deceased": dead_count,
                    "max_follow_up_days": max_time,
                    "median_follow_up_days": median_time,
                    "median_survival_days": median_survival,
                    "donors": returned_donors,
                    "returned_donors": len(returned_donors),
                    "offset": offset,
                    "limit": limit,
                    "has_more": next_offset < len(donors),
                    "next_offset": next_offset if next_offset < len(donors) else None,
                },
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}
