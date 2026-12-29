# expression_atlas_tool.py
"""
EBI Expression Atlas API tool for ToolUniverse.

Expression Atlas provides gene expression data across species and biological conditions,
including baseline (normal tissue/cell type) and differential (disease vs. normal) expression.

Data includes:
- Baseline tissue/cell-type expression from RNA-seq and proteomics
- Differential expression between conditions (disease, treatment, etc.)
- Experiment metadata and design

API Base URL: https://www.ebi.ac.uk/gxa/
No authentication required.
"""

import json
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

import requests

from .base_tool import BaseTool
from .http_utils import get_through_server_errors
from .species_forms import SCIENTIFIC, species_params
from .tool_registry import register_tool

# Base URLs
GXA_BASE = "https://www.ebi.ac.uk/gxa"

# What a 5xx from this service is, and is not.
#
# Measured on 2026-12-28, 45 attempts 15 s apart over 15.5 minutes from one
# machine: /gxa/json/experiments answered 200 nine times, /gxa/json/
# baseline_experiments and /gxa/json/search/differential_results seven times
# each, and /gxa/json/experiments/E-MTAB-2836 four times -- every other attempt
# was HTTP 500 with EBI's own "There was a technical error" page. The successes
# arrived in the same six windows for all four paths, so it is one backend
# cycling rather than four. Over the same 45 attempts the Single Cell Expression
# Atlas at /gxa/sc/json/experiments answered 200 every time, and the human pages
# at /gxa/home and /gxa/experiments answered 200 throughout.
#
# Nothing has moved: /gxa/api/, /gxa/v1/, /gxa/v2/, /gxa/json/v1/ and
# /gxa/json/v2/ are all 404, and the paths this tool uses are the ones that
# answer when the backend is up. It is an upstream outage that comes and goes,
# so the request is retried a few times and then reported for what it is.
SERVER_ERROR = (
    "Expression Atlas answered HTTP {code} after {tries} attempts. This is a "
    "fault in EBI's Expression Atlas service, not in the request: while it "
    "lasts every path under https://www.ebi.ac.uk/gxa/json/ answers the same "
    "way, the Expression Atlas web pages keep working, and the Single Cell "
    "Expression Atlas (the SCXA_* tools) is served separately and is "
    "unaffected. It has been coming and going in windows of a minute or two, "
    "so the same call often works a few minutes later. Nothing about the gene, "
    "the experiment or the condition is known from this answer."
)
ATTEMPTS = 4

# A gene search that is not cached at EBI takes 15 to 50 s.
GENE_SEARCH_TIMEOUT = 90

# How long a call waits for the list of all experiments: as long as it can when
# it needs the list, briefly when the list only adds detail.
CATALOGUE_WAIT = 90
CATALOGUE_EXTRA_WAIT = 3
CATALOGUE_MAX_AGE = 24 * 3600

_DIFFERENTIAL_CUTOFF = (
    "Expression Atlas lists a contrast only when the gene passes its cutoff "
    "(adjusted p < 0.05 and at least a 2-fold change), so an absent experiment "
    "does not show that the gene was unchanged or not measured there."
)

# The design of an experiment -- how many assays it ran, on which platform,
# across which variables -- is served only by the experiment catalogue
# (/gxa/json/experiments), not by the per-gene searches. These are the five
# catalogue fields the rows carry.
_DESIGN_FIELDS = (
    "num_assays",
    "last_update",
    "experimental_factors",
    "technology_type",
    "kingdom",
)

_DESIGN_UNAVAILABLE = (
    "Expression Atlas's experiment catalogue did not arrive in time for this "
    "call, so "
    + ", ".join(_DESIGN_FIELDS)
    + " are null on every experiment here rather than measured: null means "
    "'not read', not 'none'. The download continues in the background, so the "
    "same call a minute later usually carries them."
)

# EBI's edge returns HTTP 403 to the default python-requests User-Agent.
# A browser-like User-Agent is required for programmatic JSON access.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


_CONTRAST_FIELDS = (
    "experimentAccession",
    "experimentType",
    "experimentName",
    "species",
    "factors",
    "bioentityName",
    "bioentityIdentifier",
    "comparison",
    "contrastId",
    "foldChange",
    "pValue",
    "tStatistic",
    "regulation",
    "numReplicates",
)

MAX_REMEMBERED_SEARCHES = 32
_ROWS: "OrderedDict[Any, List[Dict[str, Any]]]" = OrderedDict()
_ROWS_LOCK = threading.Lock()


class _Catalogue:
    """The list of all experiments, downloaded once and shared by all calls.

    It is one 2 MB document that the server sends slowly at busy times. The
    download runs in the background, so that a call which gives up waiting still
    leaves the list ready for the next one.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._done: Optional[threading.Event] = None
        self._experiments: Optional[List[Dict[str, Any]]] = None
        self._error: Optional[Exception] = None
        self._loaded_at = 0.0

    def get(self, wait: float) -> Optional[List[Dict[str, Any]]]:
        """The experiments, or None if they did not arrive in time."""
        with self._lock:
            fresh = time.monotonic() - self._loaded_at < CATALOGUE_MAX_AGE
            if self._experiments is not None and fresh:
                return self._experiments
            if self._done is None:
                self._done = threading.Event()
                self._error = None
                threading.Thread(
                    target=self._download, args=(self._done,), daemon=True
                ).start()
            done = self._done
        if done.wait(wait) and self._error and wait > CATALOGUE_EXTRA_WAIT:
            raise self._error
        return self._experiments

    def prefetch(self) -> None:
        """Start the download and do not wait for it.

        The gene searches take 15 to 50 s and then want the catalogue for three
        lines of experiment design. Asked for only after the search returns, it
        got the 3 s of grace left over and almost never made it -- the first
        call of a process reported a null design every time. Started here, it
        downloads while the search runs and is ready when the rows are.
        """
        self.get(wait=0)

    def _download(self, done: threading.Event) -> None:
        try:
            response = get_through_server_errors(
                requests.get,
                f"{GXA_BASE}/json/experiments",
                timeout=60,
                headers=_HEADERS,
            )
            response.raise_for_status()
            self._experiments = response.json().get("experiments") or []
            self._loaded_at = time.monotonic()
        except Exception as e:
            self._error = e
        finally:
            with self._lock:
                self._done = None
            done.set()


_CATALOGUE = _Catalogue()


def _gene_categories(gene: str, synonyms: bool) -> List[str]:
    """Kinds of gene name to search for, most likely first."""
    if re.fullmatch(r"ENS[A-Z]*G\d+(\.\d+)?|FBgn\d+|WBGene\d+", gene, re.I):
        return ["ensgene"]
    return ["symbol", *(["synonym"] if synonyms else []), "ensgene"]


def _by_experiment(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Group differential results by experiment, strongest change first."""
    experiments: Dict[str, Dict[str, Any]] = {}
    for row in sorted(rows, key=lambda r: -abs(r.get("foldChange") or 0)):
        accession = row.get("experimentAccession") or ""
        experiment = experiments.setdefault(
            accession,
            {
                "experiment_accession": accession,
                "experiment_type": row.get("experimentType"),
                "experiment_description": row.get("experimentName"),
                "species": row.get("species"),
                "num_assays": None,
                "gene_mentioned": True,
                "factors": row.get("factors") or [],
                "comparisons": [],
            },
        )
        experiment["comparisons"].append(
            {
                "gene": row.get("bioentityName"),
                "gene_id": row.get("bioentityIdentifier"),
                "comparison": row.get("comparison"),
                "contrast_id": row.get("contrastId"),
                "log2_fold_change": row.get("foldChange"),
                "adjusted_p_value": row.get("pValue"),
                "t_statistic": row.get("tStatistic"),
                "regulation": row.get("regulation"),
                "replicates": row.get("numReplicates"),
            }
        )
    return list(experiments.values())


@register_tool("ExpressionAtlasTool")
class ExpressionAtlasTool(BaseTool):
    """
    Tool for querying EBI Expression Atlas gene expression data.

    Provides access to:
    - Baseline gene expression across tissues and cell types
    - Differential expression in disease and treatment contexts
    - Experiment search and metadata
    - Both bulk RNA-seq and single-cell data

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "get_baseline_expression"
        )

    @species_params(species=SCIENTIFIC)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Expression Atlas API call."""
        operation = self.operation

        if operation == "get_baseline_expression":
            return self._get_baseline_expression(arguments)
        elif operation == "search_differential_experiments":
            return self._search_differential_experiments(arguments)
        elif operation == "search_experiments":
            return self._search_experiments(arguments)
        elif operation == "get_experiment":
            return self._get_experiment(arguments)
        else:
            return {"status": "error", "error": f"Unknown operation: {operation}"}

    # ------------------------------------------------------------------
    # Per-gene results
    # ------------------------------------------------------------------
    def _gene_get(self, path: str, category: str, args: Dict[str, str]) -> Any:
        """One request to a gene search of the Expression Atlas website."""
        query = {"value": args["gene"]}
        if category:
            query["category"] = category
        params = {"geneQuery": json.dumps([query])}
        if args.get("condition"):
            params["conditionQuery"] = json.dumps([{"value": args["condition"]}])
        if args.get("species"):
            params["species"] = args["species"].lower()
        return get_through_server_errors(
            requests.get,
            f"{GXA_BASE}/json/{path}",
            params=params,
            timeout=max(self.timeout, GENE_SEARCH_TIMEOUT),
            headers=_HEADERS,
        )

    def _remembered(self, search: Any, args: Dict[str, str]) -> List[Dict[str, Any]]:
        """The rows of a gene search, kept so that the next page is immediate."""
        key = (search.__name__, tuple(sorted(args.items())))
        with _ROWS_LOCK:
            if key in _ROWS:
                _ROWS.move_to_end(key)
                return _ROWS[key]
        rows = search(**args)
        with _ROWS_LOCK:
            _ROWS[key] = rows
            while len(_ROWS) > MAX_REMEMBERED_SEARCHES:
                _ROWS.popitem(last=False)
        return rows

    def _differential_rows(self, **args: str) -> List[Dict[str, Any]]:
        """Contrasts in which the gene is differentially expressed."""
        for category in _gene_categories(args["gene"], synonyms=True):
            response = self._gene_get("search/differential_results", category, args)
            response.raise_for_status()
            rows = response.json().get("results") or []
            if rows:
                # A row also lists every GO term and probe of the gene (7 KB).
                return [{k: r.get(k) for k in _CONTRAST_FIELDS} for r in rows]
        return []

    def _baseline_rows(self, **args: str) -> List[Dict[str, Any]]:
        """Experiments with baseline values of the gene, one row per experiment
        or, for a developmental series, per stage."""
        categories = _gene_categories(args["gene"], synonyms=False)
        if re.fullmatch(r"AT[1-5CM]G\d{5}", args["gene"], re.I):
            # This search knows Arabidopsis loci only without a category.
            categories = [""]
        for category in categories:
            response = self._gene_get("baseline_experiments", category, args)
            if response.status_code == 400:
                # What a gene without baseline data gets:
                # "Missing property in path $['facets']['experimentType']"
                continue
            response.raise_for_status()
            data = response.json()
            columns = [c.get("factorValue") for c in data.get("columnHeaders") or []]
            rows = []
            for profile in (data.get("profiles") or {}).get("rows") or []:
                values = {
                    column: cell["value"]
                    for column, cell in zip(columns, profile.get("expressions") or [])
                    if isinstance(cell, dict) and "value" in cell
                }
                rows.append(
                    {
                        **{
                            k: profile.get(k)
                            for k in ("id", "name", "experimentType", "expressionUnit")
                        },
                        "values": values,
                    }
                )
            if rows:
                return rows
        return []

    @staticmethod
    def _page(records, arguments):
        """Slice a result list to the caller's window and describe the slice.

        Fix-R4A-10: these lists were cut to a hard-coded [:50] with no limit or
        offset parameter declared, so the tail was unreachable -- confirmed
        live that condition="cancer" reports total_count 241 and returns 50.
        The lists are ranked (by assay count, or gene-mention then assay
        count), so the truncated tail is the weakest end, but 191 of 241
        experiments simply could not be retrieved.
        """
        raw_limit = arguments.get("limit")
        limit = 50 if raw_limit in (None, "") else int(raw_limit)
        limit = max(1, min(limit, 500))
        offset = max(0, int(arguments.get("offset") or 0))

        page = records[offset : offset + limit]
        note = None
        if page and offset + len(page) < len(records):
            note = (
                f"Showing {offset + 1}-{offset + len(page)} of {len(records)}. "
                f"Re-run with offset={offset + len(page)} for the next page, or "
                "raise 'limit' (max 500)."
            )
        return page, offset, note

    @staticmethod
    def _page_fields(records, page, offset, arguments):
        """Machine-readable companion to the legacy human page note."""
        raw_limit = arguments.get("limit")
        limit = 50 if raw_limit in (None, "") else int(raw_limit)
        limit = max(1, min(limit, 500))
        has_more = offset + len(page) < len(records)
        return {
            "limit": limit,
            "has_more": has_more,
            "next_offset": offset + len(page) if has_more else None,
            "result_set_complete": offset == 0 and not has_more,
        }

    @staticmethod
    def _catalogue_index(wait: float) -> Tuple[Dict[str, Dict[str, Any]], bool]:
        """The catalogue keyed by accession, and whether it was there at all.

        The boolean is what tells an empty design apart from an unread one: a
        missing catalogue and an experiment with no recorded factors both left
        ``experimental_factors: []`` behind, and the two mean opposite things.
        """
        catalogue = _CATALOGUE.get(wait=wait)
        if not catalogue:
            return {}, False
        return {e.get("experimentAccession"): e for e in catalogue}, True

    @staticmethod
    def _design(exp: Optional[Dict[str, Any]], have_catalogue: bool) -> Dict[str, Any]:
        """The five catalogue fields of one experiment, or nulls that say so."""
        if not have_catalogue:
            return dict.fromkeys(_DESIGN_FIELDS)
        exp = exp or {}
        return {
            "num_assays": exp.get("numberOfAssays"),
            "last_update": exp.get("lastUpdate"),
            "experimental_factors": exp.get("experimentalFactors") or [],
            "technology_type": exp.get("technologyType") or [],
            "kingdom": exp.get("kingdom"),
        }

    def _add_design(
        self, experiments: List[Dict[str, Any]], wait: float
    ) -> Optional[str]:
        """Fill each row's design from the catalogue, in place.

        The per-gene searches answer with the accession and the measurement and
        nothing about the experiment that produced it. The catalogue holds the
        rest for every accession they return -- measured: 50 of 50 experiments
        from a TP53 search, and 12 of 12 from a differential search, were in it
        -- so the rows were reporting ``num_assays: null`` and omitting the
        three fields the schema declares while the answer was one lookup away.

        Returns:
            Optional[str]: a note to put on the answer when the catalogue was
            not there, so a null design is not read as an empty one.
        """
        known, have = self._catalogue_index(wait)
        for row in experiments:
            row.update(self._design(known.get(row.get("experiment_accession")), have))
        return None if have or not experiments else _DESIGN_UNAVAILABLE

    def _get_baseline_expression(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Baseline expression of a gene per tissue, in every experiment that has it."""
        gene = str(arguments.get("gene") or "").strip()
        species = arguments.get("species") or "homo sapiens"
        if not gene:
            return {"status": "error", "error": "gene parameter is required"}

        # The design of each experiment is wanted once the rows are in; start
        # its download now so it arrives alongside them.
        _CATALOGUE.prefetch()
        try:
            rows = self._remembered(
                self._baseline_rows, {"gene": gene, "species": species}
            )
        except Exception as e:
            return self._failure(e)
        if not rows:
            return {
                "status": "error",
                "error": f"Expression Atlas has no baseline expression of '{gene}' in "
                f"'{species}'. Use the official gene symbol or the Ensembl gene ID, "
                "and the full species name (e.g. 'mus musculus').",
            }

        # The gene search leaves out the design of the experiments. Add it when
        # the catalogue is at hand; the expression values do not wait for it.
        known, have_catalogue = self._catalogue_index(CATALOGUE_EXTRA_WAIT)
        results = []
        for row in rows:
            # A series is listed as "E-MTAB-4840 - Carnegie Stage 13".
            accession = (row.get("id") or "").split(" - ")[0]
            exp = known.get(accession, {})
            results.append(
                {
                    "experiment_accession": accession,
                    "experiment_name": row.get("name"),
                    "experiment_type": row.get("experimentType"),
                    "experiment_description": exp.get("experimentDescription")
                    or row.get("name"),
                    "species": exp.get("species") or species,
                    "expression_unit": row.get("expressionUnit"),
                    "expression": row["values"],
                    **self._design(exp, have_catalogue),
                }
            )
        results.sort(key=lambda x: -len(x["expression"]))
        page, offset, note = self._page(results, arguments)
        return {
            "status": "success",
            "data": {
                "gene": gene,
                "species": species,
                "baseline_experiments": page,
                "total_baseline": len(results),
                "returned_baseline": len(page),
                "offset": offset,
                **self._page_fields(results, page, offset, arguments),
                **({"page_note": note} if note else {}),
                **({} if have_catalogue else {"design_note": _DESIGN_UNAVAILABLE}),
            },
            "note": (
                f"'expression' holds the measured level of {gene} per tissue or cell "
                "type, in 'expression_unit'. A tissue that is absent was not "
                "measured in that experiment; 0 means below the Atlas cutoff (0.5 for "
                "TPM), which includes low expression such as 0.3."
            ),
            "source": "EBI Expression Atlas - Baseline Expression",
        }

    def _search_differential_experiments(
        self, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Differential results of a gene, or differential experiments on a condition."""
        gene = str(arguments.get("gene") or "").strip()
        condition = str(arguments.get("condition") or "").strip()
        species = arguments.get("species") or "homo sapiens"
        if not gene and not condition:
            return {
                "status": "error",
                "error": "Either gene or condition parameter is required",
            }

        if gene:
            _CATALOGUE.prefetch()
        try:
            if gene:
                rows = self._remembered(
                    self._differential_rows,
                    {"gene": gene, "condition": condition, "species": species},
                )
                experiments = _by_experiment(rows)
            else:
                experiments = [
                    {
                        "experiment_accession": exp.get("experimentAccession", ""),
                        "experiment_type": exp.get("rawExperimentType"),
                        "experiment_description": exp.get("experimentDescription"),
                        "species": exp.get("species"),
                        "num_assays": exp.get("numberOfAssays"),
                        "gene_mentioned": None,
                        "factors": exp.get("experimentalFactors", []),
                    }
                    for exp in self._catalogue_matches(condition, species)
                    if "DIFFERENTIAL" in (exp.get("rawExperimentType") or "")
                ]
        except Exception as e:
            return self._failure(e)

        page, offset, note = self._page(experiments, arguments)
        design_note = self._add_design(page, CATALOGUE_EXTRA_WAIT)
        data = {
            "gene": gene,
            "condition": condition,
            "species": species,
            "experiments": page,
            "experiment_count": len(experiments),
            "returned_experiments": len(page),
            "offset": offset,
            **self._page_fields(experiments, page, offset, arguments),
            **({"page_note": note} if note else {}),
            **({"design_note": design_note} if design_note else {}),
        }
        if gene:
            data["contrast_count"] = len(rows)
            data["warning"] = _DIFFERENTIAL_CUTOFF
            if not rows:
                data["warning"] = (
                    f"No result for '{gene}': either the name is not a gene symbol, "
                    "synonym or Ensembl gene ID of this species, or it passes the "
                    f"cutoff in no contrast. {_DIFFERENTIAL_CUTOFF}"
                )
        return {
            "status": "success",
            "data": data,
            "source": "EBI Expression Atlas - Differential Expression",
        }

    def _search_experiments(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Experiments with results for a gene and/or described by a condition."""
        gene = str(arguments.get("gene") or "").strip()
        condition = str(arguments.get("condition") or "").strip()
        species = arguments.get("species") or ""
        if not gene and not condition:
            return {
                "status": "error",
                "error": "Either gene or condition parameter is required",
            }

        warning = None
        if gene:
            _CATALOGUE.prefetch()
        try:
            if gene:
                # The gene searches answer for one species at a time.
                species = species or "homo sapiens"
                experiments, warning = self._experiments_of_gene(
                    gene, condition, species
                )
            else:
                experiments = [
                    {
                        "experiment_accession": exp.get("experimentAccession", ""),
                        "experiment_type": exp.get("rawExperimentType"),
                        "experiment_description": exp.get("experimentDescription"),
                        "species": exp.get("species"),
                        "num_assays": exp.get("numberOfAssays"),
                        "gene_mentioned": None,
                    }
                    for exp in self._catalogue_matches(condition, species)
                ]
        except Exception as e:
            return self._failure(e)

        page, offset, note = self._page(experiments, arguments)
        design_note = self._add_design(page, CATALOGUE_EXTRA_WAIT)
        return {
            "status": "success",
            "data": {
                "gene": gene,
                "condition": condition,
                "species": species,
                "experiments": page,
                "total_count": len(experiments),
                "returned_experiments": len(page),
                "offset": offset,
                **self._page_fields(experiments, page, offset, arguments),
                "gene_specific_count": len(experiments) if gene else 0,
                **({"page_note": note} if note else {}),
                **({"design_note": design_note} if design_note else {}),
                **({"warning": warning} if warning else {}),
            },
            "source": "EBI Expression Atlas",
        }

    def _experiments_of_gene(
        self, gene: str, condition: str, species: str
    ) -> Tuple[List[Dict[str, Any]], str]:
        """Experiments holding baseline values or differential results of a gene."""
        args = {"gene": gene, "condition": condition, "species": species}
        searches = {
            "differential": self._differential_rows,
            "baseline": self._baseline_rows,
        }
        answers: Dict[str, List[Dict[str, Any]]] = {}
        failed: Dict[str, Exception] = {}
        with ThreadPoolExecutor(max_workers=2) as pool:
            running = {
                kind: pool.submit(self._remembered, f, args)
                for kind, f in searches.items()
            }
            for kind, future in running.items():
                try:
                    answers[kind] = future.result()
                except Exception as e:
                    failed[kind] = e
        if len(failed) == len(searches):
            raise failed["differential"]

        found: Dict[str, Dict[str, Any]] = {}
        for exp in _by_experiment(answers.get("differential", [])):
            exp.pop("comparisons")
            exp.pop("factors")
            found[exp["experiment_accession"]] = {**exp, "gene_data": "differential"}
        for row in answers.get("baseline", []):
            accession = (row.get("id") or "").split(" - ")[0]
            found.setdefault(
                accession,
                {
                    "experiment_accession": accession,
                    "experiment_type": row.get("experimentType"),
                    "experiment_description": row.get("name"),
                    "species": species,
                    "num_assays": None,
                    "gene_mentioned": True,
                    "gene_data": "baseline",
                },
            )
        warning = (
            f"Every experiment listed holds results for {gene}. {_DIFFERENTIAL_CUTOFF}"
        )
        for kind, error in failed.items():
            warning = (
                f"INCOMPLETE: the search for {kind} results failed "
                f"({self._failure(error)['error']}), so such experiments are missing. "
                + warning
            )
        return list(found.values()), warning

    def _catalogue_matches(self, condition: str, species: str) -> List[Dict[str, Any]]:
        """Experiments whose description contains the condition text."""
        catalogue = _CATALOGUE.get(wait=CATALOGUE_WAIT)
        if catalogue is None:
            raise requests.exceptions.Timeout(
                "The list of all Expression Atlas experiments is still downloading "
                f"after {CATALOGUE_WAIT}s; the EBI server is slow at the moment. The "
                "download goes on, so the same call will work in a minute or two."
            )
        species, condition = species.lower(), condition.lower()
        return [
            e
            for e in catalogue
            if (not species or (e.get("species") or "").lower() == species)
            and condition in (e.get("experimentDescription") or "").lower()
        ]

    def _failure(self, e: Exception) -> Dict[str, Any]:
        """The error value for a failed request."""
        if isinstance(e, requests.exceptions.Timeout):
            text = (
                str(e)
                if "still downloading" in str(e)
                else (
                    "Expression Atlas did not answer in time. The EBI server is slow at "
                    "times; the same call usually works later, and adding a condition "
                    "makes a gene search faster."
                )
            )
        elif isinstance(e, requests.exceptions.HTTPError):
            code = e.response.status_code if e.response is not None else "unknown"
            if isinstance(code, int) and code >= 500:
                text = SERVER_ERROR.format(code=code, tries=ATTEMPTS)
            else:
                text = f"Expression Atlas API HTTP error: {code}"
        elif isinstance(e, requests.exceptions.RequestException):
            text = f"Expression Atlas API request failed: {e}"
        else:
            text = f"Unexpected error: {e}"
        return {"status": "error", "error": text}

    def _get_experiment(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get detailed metadata for a specific Expression Atlas experiment.

        Returns experiment design, assays, and analysis information.
        """
        accession = arguments.get("accession", "")

        if not accession:
            return {"status": "error", "error": "accession parameter is required"}

        try:
            url = f"{GXA_BASE}/json/experiments/{accession}"

            response = get_through_server_errors(
                requests.get, url, timeout=self.timeout, headers=_HEADERS
            )
            response.raise_for_status()
            data = response.json()

            experiment = data.get("experiment", data)

            # The `experiment` object really is sparse here -- measured live on
            # E-MTAB-2836, experimentalFactors, technologyType, contrasts,
            # numberOfAssays and pubmedIds are all null. The experiment's
            # DESIGN is not missing from the response, though: it is in
            # `columnHeaders`, one entry per assay group, which this tool did
            # not read while its description said the API "does not expose
            # per-experiment design ... through this endpoint".
            column_headers = data.get("columnHeaders") or []
            assay_groups = []
            factor_names = []
            for col in column_headers:
                if not isinstance(col, dict):
                    continue
                summary = col.get("assayGroupSummary") or {}
                properties = []
                for prop in summary.get("properties") or []:
                    if not isinstance(prop, dict):
                        continue
                    properties.append(
                        {
                            "property_name": prop.get("propertyName"),
                            "value": prop.get("testValue"),
                            "property_type": prop.get("contrastPropertyType"),
                        }
                    )
                    if (
                        prop.get("contrastPropertyType") == "FACTOR"
                        and prop.get("propertyName")
                        and prop["propertyName"] not in factor_names
                    ):
                        factor_names.append(prop["propertyName"])
                assay_groups.append(
                    {
                        "assay_group_id": col.get("assayGroupId"),
                        "factor_value": col.get("factorValue"),
                        "ontology_term_id": col.get("factorValueOntologyTermId"),
                        "replicates": summary.get("replicates"),
                        "properties": properties,
                    }
                )

            replicate_total = sum(
                group["replicates"]
                for group in assay_groups
                if isinstance(group.get("replicates"), int)
            )

            return {
                "status": "success",
                "data": {
                    "accession": experiment.get("accession", accession),
                    "type": experiment.get("type"),
                    "description": experiment.get("description"),
                    "species": experiment.get("species"),
                    "urls": experiment.get("urls") or [],
                    "factors": experiment.get("experimentalFactors") or factor_names,
                    "technology": experiment.get("technologyType", []),
                    "contrasts": experiment.get("contrasts", []),
                    "assay_groups": assay_groups,
                    "assay_group_count": len(assay_groups),
                    "assay_count": experiment.get("numberOfAssays")
                    or (replicate_total or None),
                    "last_update": experiment.get("lastUpdate"),
                    "pubmed_ids": experiment.get("pubmedIds", []),
                },
                "source": "EBI Expression Atlas",
            }

        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Expression Atlas API timeout after {self.timeout}s",
            }
        except requests.exceptions.HTTPError as e:
            status_code = (
                e.response.status_code if e.response is not None else "unknown"
            )
            if status_code == 404:
                # This used to answer the 404 with {"status": "success",
                # "data": null}. An accession that does not exist, one that
                # has been RETIRED from Expression Atlas (E-MTAB-5214 is both
                # absent from the API and absent from the 4,562-experiment
                # listing), and one mistyped are all 404s, and reporting any
                # of them as success means a caller that checks `status` is
                # told the lookup worked. GxA_get_experiment_info, over the
                # same resource, already returns an error for the same miss:
                # two tools disagreeing about one accession, and the one
                # saying success was the wrong one.
                return {
                    "status": "error",
                    "error": (
                        f"Expression Atlas has no experiment {accession} (HTTP "
                        "404). The accession does not exist, is mistyped, or "
                        "has been retired from Expression Atlas -- a retired "
                        "accession can still resolve in ArrayExpress/BioStudies "
                        "while being absent here. Use "
                        "ExpressionAtlas_search_experiments to find the "
                        "accessions Expression Atlas currently holds."
                    ),
                    "error_details": {
                        "type": "NotFound",
                        "accession": accession,
                        "http_status": 404,
                        "retriable": False,
                    },
                }
            if isinstance(status_code, int) and status_code >= 500:
                return {
                    "status": "error",
                    "error": SERVER_ERROR.format(code=status_code, tries=ATTEMPTS),
                    "error_details": {
                        "type": "UpstreamServerError",
                        "accession": accession,
                        "http_status": status_code,
                        "retriable": True,
                    },
                }
            return {
                "status": "error",
                "error": f"Expression Atlas API HTTP error: {status_code}",
            }
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Expression Atlas API request failed: {str(e)}",
            }
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}
