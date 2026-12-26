"""
NHANES Tool

Provides information about NHANES (National Health and Nutrition Examination Survey) datasets.
Supports dataset discovery, search, and direct XPT download+parse for analysis.
"""

from __future__ import annotations

import html as html_lib
import io
import math
import re
from typing import TYPE_CHECKING, Dict, Any, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

if TYPE_CHECKING:
    import pandas as pd


@register_tool("NHANESTool")
class NHANESTool(BaseTool):
    """NHANES data information tool."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint = tool_config["fields"]["endpoint"]

    # Published NHANES continuous cycles, newest first. Each is a real CDC
    # release; note there is no standalone 2019-2020 cycle -- field work was
    # cut short by COVID-19 and those data ship as the "2017-2020 pre-pandemic"
    # files instead.
    _CYCLES = [
        "2021-2023",
        "2017-2018",
        "2015-2016",
        "2013-2014",
        "2011-2012",
        "2009-2010",
        "2007-2008",
        "2005-2006",
        "2003-2004",
        "2001-2002",
        "1999-2000",
    ]
    # Field work of 2019 to March 2020 merged with 2017-2018, files named P_*.
    _PREPANDEMIC = "2017-2020"

    _COMPONENTS = [
        "Demographics",
        "Dietary",
        "Examination",
        "Laboratory",
        "Questionnaire",
    ]

    @staticmethod
    def _datapage_url(component: str, cycle: str) -> str:
        """Build the CDC data-listing URL for a component within a cycle."""
        return (
            "https://wwwn.cdc.gov/nchs/nhanes/search/datapage.aspx"
            f"?Component={component}&{NHANESTool._cycle_query(cycle)}"
        )

    @staticmethod
    def _cycle_query(cycle: str) -> str:
        # CDC lists the two cycles longer than two years only by their name;
        # CycleBeginYear=2021 is an empty page.
        if cycle in (NHANESTool._PREPANDEMIC, "2021-2023"):
            return f"Cycle={cycle}"
        return f"CycleBeginYear={cycle.split('-')[0]}"

    @classmethod
    def _known_cycles(cls) -> list:
        return [cls._CYCLES[0], cls._PREPANDEMIC, *cls._CYCLES[1:]]

    def _get_dataset_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get NHANES dataset information."""
        year = arguments.get("year")
        component = arguments.get("component")

        # An unrecognised cycle used to fall through to the two most recent
        # ones, so asking for 2021-2023 returned rows labelled 2017-2018 under
        # status "success". Reject it instead of answering about another year.
        if year and year not in self._known_cycles():
            return {
                "status": "error",
                "error": (
                    f"Unknown NHANES cycle '{year}'. Valid cycles: "
                    f"{', '.join(self._known_cycles())}. NHANES has no standalone "
                    "2019-2020 cycle; those data are published as the "
                    "2017-2020 pre-pandemic files (cycle '2017-2020')."
                ),
            }

        cycles_to_show = [year] if year else self._CYCLES[:2]
        components = [component] if component else self._COMPONENTS

        datasets = [
            {
                "name": f"NHANES {comp} - {cycle}",
                "year": cycle,
                "component": comp,
                "download_url": self._datapage_url(comp, cycle),
                "description": f"NHANES {comp} data for {cycle}",
            }
            for cycle in cycles_to_show
            for comp in components
        ]

        return {
            "status": "success",
            "data": {
                "datasets": datasets,
                "count": len(datasets),
                "cycles_covered": cycles_to_show,
                "note": "download_url opens the CDC listing of data files for that component and cycle. Files are XPT (SAS transport); use NHANES_download_and_parse to fetch and parse one directly.",
            },
            "metadata": {
                "source": "CDC NHANES",
                "endpoint": self.endpoint,
                "query": arguments,
            },
        }

    def _search_datasets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search NHANES variable list dynamically via CDC website.

        Queries the actual NHANES variable catalog at wwwn.cdc.gov instead
        of using hardcoded keyword lists.
        """
        search_term = arguments.get("search_term", "").lower()
        year = arguments.get("year")
        limit = arguments.get("limit", 20)
        offset = arguments.get("offset", 0)

        if year and year not in self._known_cycles():
            return {
                "status": "error",
                "error": (
                    f"Unknown NHANES cycle '{year}'. Valid cycles: "
                    f"{', '.join(self._known_cycles())}."
                ),
            }
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            return {"status": "error", "error": "limit must be a positive integer"}
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {
                "status": "error",
                "error": "offset must be a non-negative integer",
            }

        # Omitting `year` used to silently restrict the search to a single
        # hardcoded cycle (2017-2018), which reported a false "no results"
        # for datasets renamed or dropped in that one cycle (e.g. searching
        # "phenols" found nothing even though other cycles measured them).
        # Search the two most recent cycles by default instead, matching
        # `_get_dataset_info`'s documented "omit year -> two most recent
        # cycles" behavior.
        cycles = [year] if year else self._CYCLES[:2]
        components = [
            "Demographics",
            "Dietary",
            "Examination",
            "Laboratory",
            "Questionnaire",
        ]

        datasets: list = []
        seen_files: set = set()
        cycles_searched: list = []
        failures: list = []
        for cycle in cycles:
            cycles_searched.append(cycle)
            failures += (
                self._search_cycle(cycle, components, search_term, datasets, seen_files)
                or []
            )
        if len(failures) == len(cycles) * len(components):
            return {
                "status": "error",
                "error": (
                    "The CDC variable catalog could not be read, so nothing is "
                    f"known about what matches '{search_term}': {failures[0]}"
                ),
            }

        total = len(datasets)
        page = datasets[offset : offset + limit]
        has_more = offset + len(page) < total

        return {
            "status": "success",
            "data": {
                "datasets": page,
                "count": len(page),
                "total_count": total,
                "search_term": search_term,
                "cycles_searched": cycles_searched,
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "next_offset": offset + len(page) if has_more else None,
                "result_set_complete": (
                    offset == 0 and len(page) == total and not failures
                ),
            },
            "metadata": {
                "source": "NHANES Variable List (wwwn.cdc.gov)",
                "components_searched": components,
                **(
                    {
                        "not_searched": failures,
                        "note": (
                            f"{len(failures)} part(s) of the catalog could not be "
                            "read; total_count leaves them out."
                        ),
                    }
                    if failures
                    else {}
                ),
            },
        }

    def _search_cycle(
        self,
        cycle: str,
        components: list,
        search_term: str,
        datasets: list,
        seen_files: set,
    ) -> list:
        """Search one cycle's variable list, appending hits in place.

        Returns what could not be read, one text per component.
        """
        failures: list = []
        for component in components:
            url = (
                "https://wwwn.cdc.gov/Nchs/Nhanes/search/variablelist.aspx"
                f"?Component={component}&{self._cycle_query(cycle)}"
            )
            try:
                resp = requests.get(url, timeout=15)
                if resp.status_code != 200:
                    failures.append(f"{component} {cycle}: HTTP {resp.status_code}")
                    continue
                html = resp.text
                # Each row has 8 <td> cells: VarName, VarDesc, FileName,
                # FileDesc, CycleBegin, CycleEnd, Component, UseConstraints.
                # The last cell is "None" for a public file or "RDC Only" for
                # one withheld from the public site and released only through
                # an approved NHANES Research Data Center project (136 of the
                # 885 Laboratory 2017-2018 variables are RDC Only). Dropping it
                # meant a restricted file (e.g. HSV_J_R, Herpes Simplex Virus
                # Type 2) came back with a public download_url that 404s,
                # indistinguishable from a file a caller can actually fetch.
                rows = re.findall(
                    r"<td>([^<]+)</td>\s*<td>([^<]+)</td>"
                    r"<td>([^<]+)</td>\s*<td>([^<]+)</td>"
                    r"<td>[^<]*</td>\s*<td>[^<]*</td>"
                    r"<td>[^<]*</td>\s*<td>([^<]*)</td>",
                    html,
                )
                if not rows:
                    # Every component of every cycle has variables: no row
                    # means another page (maintenance, block) was sent.
                    failures.append(f"{component} {cycle}: no variable table")
                    continue
                for row_cells in rows:
                    (
                        var_name,
                        var_desc,
                        file_name,
                        file_desc,
                        use_constraints,
                    ) = (html_lib.unescape(cell) for cell in row_cells)
                    if search_term and not any(
                        search_term in s.lower()
                        for s in [var_desc, var_name, file_desc]
                    ):
                        continue
                    if file_name not in seen_files:
                        seen_files.add(file_name)
                        constraint = use_constraints.strip() or "None"
                        public = constraint.lower() == "none"
                        public_url = self._build_xpt_url(cycle, file_name)
                        row = {
                            "file_name": file_name,
                            "file_description": file_desc,
                            "component": component,
                            "matching_variable": var_name,
                            "variable_description": var_desc,
                            "cycle": cycle,
                            "use_constraints": constraint,
                            "publicly_downloadable": public,
                            # A restricted file is not on the public CDC site,
                            # so a public download_url would 404; return null
                            # for it rather than a link that cannot be fetched.
                            "download_url": public_url if public else None,
                        }
                        if not public:
                            row["access_note"] = (
                                f"Restricted ('{constraint}'): this file is not "
                                "on the public NHANES site and requires an "
                                "approved NHANES Research Data Center (RDC) "
                                "project. download_url is null for that reason."
                            )
                        datasets.append(row)
            except Exception as exc:
                failures.append(f"{component} {cycle}: {type(exc).__name__}: {exc}")
        return failures

    @classmethod
    def _cycle_suffix(cls, cycle: str) -> Optional[str]:
        """File name suffix of a cycle: none for 1999-2000, _B for 2001-2002, ..."""
        if cycle not in cls._CYCLES:
            return None
        index = (int(cycle.split("-")[0]) - 1999) // 2
        return f"_{chr(ord('A') + index)}" if index else ""

    # Component -> default filename prefix (without suffix)
    _COMPONENT_PREFIX = {
        "Demographics": "DEMO",
        "Dietary": "DR1TOT",
        "DietaryDay2": "DR2TOT",
        "Examination": "BPX",  # Blood pressure as default exam
        "BodyMeasures": "BMX",
        "Questionnaire": "PFQ",  # Physical functioning as default
    }

    def _resolve_filename(
        self, component: str, cycle: str, dataset_name: Optional[str] = None
    ) -> str:
        """Resolve component + cycle to the XPT filename (without .XPT)."""
        if cycle == self._PREPANDEMIC:
            name = dataset_name or self._COMPONENT_PREFIX.get(component)
            if not name or name.startswith("P_"):
                return name or ""
            return f"P_{name}"
        suffix = self._cycle_suffix(cycle)
        if suffix is None:
            return ""

        if dataset_name:
            # Fix-R16B-2: nhanes_search_datasets' own results carry the
            # cycle suffix already (e.g. file_name "BMX_J") -- confirmed
            # live that passing that value straight through here appended
            # the suffix a second time ("BMX_J" + "_J" -> 404 downloading
            # BMX_J_J.XPT). Don't double it if it's already present.
            if not suffix or dataset_name.endswith(suffix):
                return dataset_name
            return f"{dataset_name}{suffix}"

        prefix = self._COMPONENT_PREFIX.get(component)
        if not prefix:
            return ""
        # One recall day, in one file, before 2003.
        if prefix in ("DR1TOT", "DR2TOT") and cycle in ("1999-2000", "2001-2002"):
            if prefix == "DR2TOT":
                return ""
            prefix = "DRXTOT"
        return f"{prefix}{suffix}"

    def _build_xpt_url(self, cycle: str, filename: str) -> str:
        """Build the CDC download URL for an XPT file."""
        start_year = cycle.split("-")[0]
        return (
            f"https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/"
            f"{start_year}/DataFiles/{filename}.XPT"
        )

    # pandas' XPORT reader converts an all-zero 8-byte IBM float to this exact
    # value instead of 0.0 -- its IBM-to-IEEE754 conversion (_parse_float_vec
    # in pandas.io.sas.sas_xport) has no special case for an all-zero byte
    # pattern, so the exponent-bias arithmetic produces a tiny denormalized
    # double rather than true zero. Confirmed by running that exact function
    # against an 8-zero-byte input: it returns 5.397605346934028e-79 every
    # time, not a range of "small" values, so this can be sanitized as an
    # exact match with no risk to genuine (always much larger) NHANES values.
    _SAS_XPORT_ZERO_ARTIFACT = 5.397605346934028e-79

    def _download_xpt(self, url: str) -> pd.DataFrame:
        """Download and parse an XPT file from CDC. Returns a DataFrame."""
        # Imported here: only the download-and-parse tool needs pandas.
        import pandas as pd

        resp = requests.get(url, timeout=120)
        if resp.status_code != 200:
            raise ValueError(f"HTTP {resp.status_code} downloading {url}")
        # CDC returns XPT content (possibly gzip-transported, requests handles that)
        content = resp.content
        if len(content) < 100:
            raise ValueError(f"Empty or invalid response from {url}")
        # Check for HTML error page (CDC returns 200 with HTML for missing files)
        if content[:5] == b"<!DOC" or content[:5] == b"<html":
            raise ValueError(f"File not found at {url} (CDC returned HTML error page)")
        # Imported here: the other two NHANES tools do not need it
        import pandas as pd

        df = pd.read_sas(io.BytesIO(content), format="xport")
        return df.replace(self._SAS_XPORT_ZERO_ARTIFACT, 0.0)

    @staticmethod
    def _format_age_bounds(age_min, age_max) -> str:
        """Format age bounds into a human-readable string like '>= 60 and <= 80'."""
        parts = []
        if age_min is not None:
            parts.append(f">={age_min}")
        if age_max is not None:
            parts.append(f"<={age_max}")
        return " and ".join(parts)

    @staticmethod
    def _filter_by_age(df: pd.DataFrame, age_min, age_max) -> pd.DataFrame:
        """Filter DataFrame by RIDAGEYR bounds."""
        if age_min is not None:
            df = df[df["RIDAGEYR"] >= age_min]
        if age_max is not None:
            df = df[df["RIDAGEYR"] <= age_max]
        return df

    def _compute_summary_stats(self, df: pd.DataFrame) -> Dict[str, Any]:
        """Compute summary statistics for numeric columns."""
        stats = {}
        for col in df.select_dtypes(include=["number"]).columns:
            series = df[col].dropna()
            n = len(series)
            if n == 0:
                stats[col] = {
                    "count": 0,
                    "mean": None,
                    "std": None,
                    "min": None,
                    "max": None,
                }
                continue
            stats[col] = {
                "count": n,
                "mean": round(float(series.mean()), 4),
                "std": round(float(series.std()), 4),
                "min": round(float(series.min()), 4),
                "max": round(float(series.max()), 4),
            }
        return stats

    def _download_and_parse(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Download an NHANES XPT file, parse it, and return structured data."""
        component = arguments.get("component", "")
        cycle = arguments.get("cycle", "")
        dataset_name = arguments.get("dataset_name")
        variables = arguments.get("variables")
        age_min = arguments.get("age_min")
        age_max = arguments.get("age_max")
        max_rows = arguments.get("max_rows", 5000)

        if not component or not cycle:
            return {
                "status": "error",
                "error": "Both 'component' and 'cycle' are required.",
            }

        if component == "Laboratory" and not dataset_name:
            return {
                "status": "error",
                "error": (
                    "Laboratory component requires 'dataset_name' "
                    "(e.g., 'CBC', 'BIOPRO', 'GHB', 'GLU', 'TRIGLY', 'HDL', 'TCHOL'). "
                    "Use nhanes_search_datasets to discover available dataset names."
                ),
            }
        # Fix-R16B-1: Examination and Questionnaire, like Laboratory, each
        # span many distinct files (Examination: BMX body measures, BPX
        # blood pressure, AUX audiometry, OHXDEN oral health, ...). The old
        # _COMPONENT_PREFIX fallback silently picked one arbitrary file
        # (BPX for Examination) regardless of which `variables` were
        # actually requested -- confirmed live that requesting BMXBMI/BMXWT
        # without dataset_name silently downloaded the blood-pressure file
        # instead and returned status:"success" with the requested
        # variables missing. Require dataset_name here too, matching the
        # precedent already set for Laboratory.
        if component in ("Examination", "Questionnaire") and not dataset_name:
            return {
                "status": "error",
                "error": (
                    f"'{component}' component has multiple distinct files and "
                    "requires 'dataset_name' to disambiguate which one to "
                    "download (e.g., 'BMX' for body measures, 'BPX' for blood "
                    "pressure under Examination). "
                    "Use nhanes_search_datasets to discover available dataset names."
                ),
            }

        filename = self._resolve_filename(component, cycle, dataset_name)
        if not filename:
            return {
                "status": "error",
                "error": (
                    f"Cannot resolve filename for component='{component}', "
                    f"cycle='{cycle}'. Supported cycles: "
                    f"{', '.join(self._known_cycles())}. "
                    "DietaryDay2 starts in 2003-2004."
                ),
            }

        url = self._build_xpt_url(cycle, filename)

        try:
            df = self._download_xpt(url)
        except ValueError as exc:
            return {"status": "error", "error": str(exc)}
        except Exception as exc:
            return {
                "status": "error",
                "error": f"Failed to download/parse {url}: {exc}",
            }

        # Age filtering: merge with DEMO if needed
        age_filter_desc = None
        warnings = []
        if age_min is not None or age_max is not None:
            bounds = self._format_age_bounds(age_min, age_max)
            if component == "Demographics":
                if "RIDAGEYR" in df.columns:
                    df = self._filter_by_age(df, age_min, age_max)
                    age_filter_desc = f"RIDAGEYR {bounds}"
                else:
                    warnings.append("RIDAGEYR not found in Demographics")
            elif "SEQN" in df.columns:
                demo_filename = self._resolve_filename("Demographics", cycle)
                if demo_filename:
                    demo_url = self._build_xpt_url(cycle, demo_filename)
                    try:
                        demo_df = self._download_xpt(demo_url)
                        demo_subset = self._filter_by_age(
                            demo_df[["SEQN", "RIDAGEYR"]], age_min, age_max
                        )
                        valid_seqns = set(demo_subset["SEQN"].dropna())
                        df = df[df["SEQN"].isin(valid_seqns)]
                        age_filter_desc = (
                            f"RIDAGEYR {bounds} (merged with {demo_filename})"
                        )
                    except Exception as exc:
                        return {
                            "status": "error",
                            "error": (
                                "The age filter could not be applied: ages are in "
                                f"{demo_filename}, which failed to load ({exc}). "
                                "Without age_min/age_max the file itself loads."
                            ),
                        }

        # Variable selection
        if variables:
            cols_to_keep = list(dict.fromkeys(["SEQN"] + variables))
            available = [c for c in cols_to_keep if c in df.columns]
            missing = [c for c in cols_to_keep if c not in df.columns]
            df = df[available]
            if missing:
                warnings.append(f"Missing variables: {missing}")

        total_rows = len(df)
        summary = self._compute_summary_stats(df)

        # Convert to JSON-safe records (replace NaN/inf with None)
        records = df.head(max_rows).to_dict(orient="records")
        for row in records:
            for key, val in row.items():
                if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
                    row[key] = None

        metadata: Dict[str, Any] = {
            "source": "CDC NHANES",
            "download_url": url,
            "cycle": cycle,
            "component": component,
            "dataset_name": filename,
        }
        if age_filter_desc:
            metadata["age_filter"] = age_filter_desc
        if variables:
            metadata["variables_requested"] = variables
        if warnings:
            metadata["warnings"] = warnings

        return {
            "status": "success",
            "data": {
                "columns": list(df.columns),
                "dtypes": {col: str(dtype) for col, dtype in df.dtypes.items()},
                "total_rows": total_rows,
                "returned_rows": len(records),
                "records": records,
                "summary_statistics": summary,
            },
            "metadata": metadata,
        }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the NHANES tool."""
        if self.endpoint == "dataset_info":
            return self._get_dataset_info(arguments)
        elif self.endpoint == "search":
            return self._search_datasets(arguments)
        elif self.endpoint == "download_and_parse":
            return self._download_and_parse(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}
