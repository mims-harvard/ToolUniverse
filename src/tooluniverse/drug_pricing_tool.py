"""US drug pricing and spending from keyless public government open data.

Two authoritative, previously uncovered resources:

* Medicaid NADAC (National Average Drug Acquisition Cost) --
  ``data.medicaid.gov`` DKAN datastore. The CMS pharmacy-acquisition-cost
  benchmark, surveyed from retail pharmacies and published weekly as a
  per-unit cost by National Drug Code (NDC). This is the reference price
  state Medicaid programs use; it is the closest public proxy for the actual
  acquisition cost of a drug product. Public domain, US.
* CMS "Spending by Drug" dashboards -- ``data.cms.gov`` data-api. Annual
  total and per-unit/-claim/-beneficiary Medicare Part D, Medicare Part B,
  and Medicaid spending by drug, with year-over-year change and a 5-year
  compound annual growth rate (CAGR). Public domain, US.

Neither needs an API key. Every upstream field is kept verbatim in each
record; parsed numeric helpers are added alongside, never in place of, the
raw strings. Checked live 2026-12-12.
"""

from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .http_utils import upstream_reason_suffix
from .tool_registry import register_tool

MEDICAID_DATASTORE = "https://data.medicaid.gov/api/1/datastore/query"
MEDICAID_METASTORE = "https://data.medicaid.gov/api/1/metastore/schemas/dataset/items"
CMS_DATA_API = "https://data.cms.gov/data-api/v1/dataset"
TIMEOUT = 30

# How many weekly NADAC rows are pulled before collapsing to the latest row per
# NDC. The caller's ``limit`` then applies to the distinct NDCs found inside
# this window, so the window size has to be disclosed with the answer.
NADAC_SCAN_ROWS = 500

# Known NADAC yearly dataset ids (data.medicaid.gov publishes one per calendar
# year). The latest known year is the default; if a caller asks for a newer
# year not listed here the tool resolves it live from the metastore.
NADAC_DATASET_BY_YEAR = {
    2013: "1fe73992-cbfd-5109-97bc-dee8b33fdcff",
    2014: "ba0c3734-8012-549a-8f50-2ff389d0e0ef",
    2015: "4d7af295-2132-55a8-b40c-d6630061f3e8",
    2016: "7656fc17-f1b4-566b-9a2d-c4a4f2ac7ae1",
    2017: "1c5d0fc9-693a-534a-8240-4627d9362b0d",
    2018: "8de1b213-73c5-552b-b84e-ac795f34d056",
    2019: "76a1984a-6d69-5e4d-86c8-65eb31f0506d",
    2020: "c933dc16-7de9-52b6-8971-4b75992673e0",
    2021: "d5eaf378-dcef-5779-83de-acdd8347d68e",
    2022: "dfa2ab14-06c2-457a-9e36-5cb6d80f8d93",
    2023: "4a00010a-132b-4e4d-a611-543c9521280f",
    2024: "99315a95-37ac-4eee-946a-3c523b4c481e",
    2025: "f38d0706-1239-442c-a3cc-40ef1b686ac0",
    2026: "fbb83258-11c7-47f5-8b18-5f8e79f7e704",
}

# CMS annual "Spending by Drug" dataset ids (latest release, data year 2024).
CMS_SPENDING_DATASETS = {
    "part_d": "7e0b4365-fd63-4a29-8f5e-e0ac9f66a81b",
    "part_b": "76a714ad-3a2c-43ac-b76d-9dadf8f7d890",
    "medicaid": "be64fce3-e835-4589-b46b-024198e524a6",
}
CMS_PROGRAM_LABEL = {
    "part_d": "CMS Medicare Part D Spending by Drug",
    "part_b": "CMS Medicare Part B Spending by Drug",
    "medicaid": "CMS Medicaid Spending by Drug",
}


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        text = str(value).strip()
        if text == "":
            return None
        return float(text)
    except (TypeError, ValueError):
        return None


def _timeout(name: str) -> Dict[str, Any]:
    return {
        "status": "error",
        "error": f"{name} did not answer within {TIMEOUT}s.",
        "retryable": True,
    }


def _req_error(name: str, exc: Exception) -> Dict[str, Any]:
    return {
        "status": "error",
        "error": f"{name} request failed: {exc}",
        "retryable": True,
    }


def _spending_pagination(found_rows: Any, offset: int, returned: int) -> Dict[str, Any]:
    """Disclose how much of a CMS spending result set this page covers."""
    if not isinstance(found_rows, int):
        return {
            "total_matching_rows": None,
            "total_matching_rows_is_exact": False,
            "has_more": None,
            "next_offset": None,
            "truncated": None,
            "note_on_total": "CMS did not answer the row-count request, so how many "
            "rows this keyword matches in total is unknown for this call.",
        }
    has_more = offset + returned < found_rows
    return {
        "total_matching_rows": found_rows,
        "total_matching_rows_is_exact": True,
        "has_more": has_more,
        "next_offset": offset + returned if has_more else None,
        "truncated": offset > 0 or has_more,
        "result_set_complete": offset == 0 and returned == found_rows,
    }


@register_tool("MedicaidNADACTool")
class MedicaidNADACTool(BaseTool):
    """Medicaid NADAC per-unit pharmacy acquisition cost by drug name or NDC."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", TIMEOUT)

    def _resolve_year_dataset(self, year: int) -> Optional[str]:
        ds = NADAC_DATASET_BY_YEAR.get(year)
        if ds:
            return ds
        # Future year not yet hard-coded: resolve live from the metastore.
        try:
            resp = requests.get(
                MEDICAID_METASTORE,
                params={"limit": 500},
                headers={"accept": "application/json"},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            items = resp.json()
        except Exception:
            return None
        title_prefix = f"NADAC (National Average Drug Acquisition Cost) {year}"
        for item in items if isinstance(items, list) else []:
            if str(item.get("title", "")).strip() == title_prefix:
                return item.get("identifier")
        return None

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        drug = (arguments.get("drug") or "").strip()
        ndc = (arguments.get("ndc") or "").strip()
        if not drug and not ndc:
            return {
                "status": "error",
                "error": "Provide either 'drug' (name substring, e.g. 'atorvastatin') "
                "or 'ndc' (11-digit National Drug Code, no dashes).",
            }

        year = arguments.get("year")
        if isinstance(year, bool) or not isinstance(year, int):
            year = max(NADAC_DATASET_BY_YEAR)
        dataset_id = self._resolve_year_dataset(year)
        if not dataset_id:
            return {
                "status": "error",
                "error": f"No NADAC dataset is available for year {year}. "
                f"Known years: {min(NADAC_DATASET_BY_YEAR)}-{max(NADAC_DATASET_BY_YEAR)}.",
            }

        limit = arguments.get("limit")
        if isinstance(limit, bool) or not isinstance(limit, int):
            limit = 50
        limit = max(1, min(limit, 200))

        conditions: List[Dict[str, Any]] = []
        if ndc:
            conditions.append({"property": "ndc", "value": ndc, "operator": "="})
        if drug:
            conditions.append(
                {
                    "property": "ndc_description",
                    # Wildcard on BOTH sides: the documented behaviour is a
                    # substring match on the NDC description, and the
                    # description leads with the first ingredient, so an
                    # anchored pattern hides every combination product whose
                    # second ingredient the caller asked for (e.g. 'clav' ->
                    # 'AMOX-CLAV 200-28.5 MG/5 ML SUS').
                    "value": f"%{drug.upper()}%",
                    "operator": "like",
                }
            )
        body = {
            "conditions": conditions,
            "sorts": [{"property": "effective_date", "order": "desc"}],
            # Fetch a generous page of the most recent rows, then collapse to the
            # latest effective_date per distinct NDC below.
            "limit": NADAC_SCAN_ROWS,
        }

        try:
            resp = requests.post(
                f"{MEDICAID_DATASTORE}/{dataset_id}/0",
                json=body,
                headers={
                    "Content-Type": "application/json",
                    "accept": "application/json",
                },
                timeout=self.timeout,
            )
        except requests.exceptions.Timeout:
            return _timeout("Medicaid NADAC")
        except requests.exceptions.RequestException as exc:
            return _req_error("Medicaid NADAC", exc)

        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"Medicaid NADAC returned HTTP {resp.status_code}"
                f"{upstream_reason_suffix(resp)}",
                "retryable": resp.status_code in (429, 500, 502, 503, 504),
            }
        try:
            payload = resp.json()
        except ValueError:
            return {
                "status": "error",
                "error": "Medicaid NADAC returned a non-JSON response.",
                "retryable": True,
            }

        rows = payload.get("results") or []
        latest_by_ndc: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            key = row.get("ndc")
            if key and key not in latest_by_ndc:
                # rows are sorted by effective_date desc, so first seen is latest
                enriched = dict(row)
                enriched["nadac_per_unit_value"] = _to_float(row.get("nadac_per_unit"))
                latest_by_ndc[key] = enriched
        distinct_found = len(latest_by_ndc)
        records = list(latest_by_ndc.values())[:limit]
        rows_scanned = len(rows)

        if not records:
            return {
                "status": "success",
                "data": [],
                "metadata": {
                    "source": f"Medicaid NADAC {year} (data.medicaid.gov)",
                    "query": {"drug": drug or None, "ndc": ndc or None, "year": year},
                    "note": "No NADAC rows matched. NADAC is keyed on the exact "
                    "NDC-description text (brand/generic + strength + form, e.g. "
                    "'ATORVASTATIN 40 MG TABLET'); try a shorter name fragment, a "
                    "different year, or an exact 11-digit NDC.",
                },
            }
        truncated = distinct_found > len(records)
        scan_window_full = rows_scanned >= NADAC_SCAN_ROWS
        completeness: List[str] = []
        if truncated:
            completeness.append(
                f"Only the first {len(records)} of {distinct_found} distinct NDCs "
                f"found in this scan are in 'data' because limit={limit}; raise "
                "limit (max 200) or narrow 'drug' to see the rest."
            )
        if scan_window_full and distinct_found >= len(records):
            completeness.append(
                f"The match was resolved from the {NADAC_SCAN_ROWS} most recent "
                "weekly rows only, so further NDCs may exist beyond that window; "
                "narrow 'drug' (e.g. add the strength) for an exhaustive list."
            )
        return {
            "status": "success",
            "data": records,
            "metadata": {
                "source": f"Medicaid NADAC {year} (data.medicaid.gov, public domain)",
                "query": {"drug": drug or None, "ndc": ndc or None, "year": year},
                "distinct_ndcs_returned": len(records),
                "distinct_ndcs_found_in_scan": distinct_found,
                "truncated_by_limit": truncated,
                "rows_scanned": rows_scanned,
                "scan_row_window": NADAC_SCAN_ROWS,
                "total_matching_rows": payload.get("count"),
                "completeness_note": " ".join(completeness)
                or "Every distinct NDC matching this query is in 'data'.",
                "field_note": "nadac_per_unit is the US-dollar acquisition cost per "
                "pricing_unit (EA each, ML, GM); multiply by the package quantity for "
                "a pack price. pharmacy_type_indicator C/I = chain+independent; otc Y/N "
                "marks over-the-counter products; classification_for_rate_setting G/B "
                "= generic/brand. Rows are collapsed to the most recent effective_date "
                "per NDC from the latest weekly survey rows.",
            },
        }


@register_tool("CMSDrugSpendingTool")
class CMSDrugSpendingTool(BaseTool):
    """CMS annual Medicare Part D / Part B / Medicaid spending by drug."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", TIMEOUT)
        self.program = tool_config.get("program", "part_d")

    def _found_rows(self, dataset_id: str, drug: str) -> Any:
        """How many rows the keyword matches, from the dataset's stats endpoint.

        Returns None when CMS does not answer: the page is still worth serving,
        and the metadata says the total is unknown rather than guessing one.
        """
        try:
            resp = requests.get(
                f"{CMS_DATA_API}/{dataset_id}/data/stats",
                params={"keyword": drug},
                headers={"accept": "application/json"},
                timeout=self.timeout,
            )
            if resp.status_code != 200:
                return None
            found = resp.json().get("found_rows")
        except (requests.exceptions.RequestException, ValueError, AttributeError):
            return None
        return found if isinstance(found, int) and not isinstance(found, bool) else None

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        program = (arguments.get("program") or self.program or "part_d").strip()
        if program not in CMS_SPENDING_DATASETS:
            return {
                "status": "error",
                "error": f"Unknown program '{program}'. Valid: part_d, part_b, medicaid.",
            }
        drug = (arguments.get("drug") or "").strip()
        if not drug:
            return {
                "status": "error",
                "error": "Provide 'drug' (a brand or generic drug name, e.g. "
                "'Eliquis' or 'apixaban'; for Part B an HCPCS description term also "
                "works, e.g. 'infliximab').",
            }
        limit = arguments.get("limit")
        if isinstance(limit, bool) or not isinstance(limit, int):
            limit = 20
        limit = max(1, min(limit, 100))
        offset = arguments.get("offset")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            offset = 0

        dataset_id = CMS_SPENDING_DATASETS[program]
        try:
            resp = requests.get(
                f"{CMS_DATA_API}/{dataset_id}/data",
                params={"keyword": drug, "size": limit, "offset": offset},
                headers={"accept": "application/json"},
                timeout=self.timeout,
            )
        except requests.exceptions.Timeout:
            return _timeout(CMS_PROGRAM_LABEL[program])
        except requests.exceptions.RequestException as exc:
            return _req_error(CMS_PROGRAM_LABEL[program], exc)

        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"{CMS_PROGRAM_LABEL[program]} returned HTTP {resp.status_code}"
                f"{upstream_reason_suffix(resp)}",
                "retryable": resp.status_code in (429, 500, 502, 503, 504),
            }
        try:
            payload = resp.json()
        except ValueError:
            return {
                "status": "error",
                "error": f"{CMS_PROGRAM_LABEL[program]} returned a non-JSON response.",
                "retryable": True,
            }

        rows = payload if isinstance(payload, list) else []
        # ``size`` caps the page at 100 rows and the data endpoint says nothing
        # about how many rows the keyword matched: 'metformin' matches 128 Part D
        # rows, so a default call returned 20 of them and disclosed neither the
        # total nor that there were more. The dataset's own stats endpoint
        # reports it.
        found_rows = self._found_rows(dataset_id, drug)
        if not rows:
            return {
                "status": "success",
                "data": [],
                "metadata": {
                    "source": f"{CMS_PROGRAM_LABEL[program]} (data year 2024)",
                    "program": program,
                    "query": {"drug": drug, "limit": limit, "offset": offset},
                    **_spending_pagination(found_rows, offset, 0),
                    "note": (
                        f"Offset {offset} is past the last of the {found_rows} rows "
                        "this keyword matches; lower the offset."
                        if found_rows and offset >= found_rows
                        else "No drug matched the keyword in this dataset. The keyword "
                        "matches brand/generic name text (and, for Part B, the HCPCS "
                        "description); try the active-ingredient generic name."
                    ),
                },
            }
        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "source": f"{CMS_PROGRAM_LABEL[program]} (data.cms.gov, data year 2024, public domain)",
                "program": program,
                "query": {"drug": drug, "limit": limit, "offset": offset},
                "rows_returned": len(rows),
                **_spending_pagination(found_rows, offset, len(rows)),
                "field_note": "Each record carries Tot_Spndng_YYYY (total program "
                "spending, USD), Tot_Dsg_Unts_YYYY (dosage units), Tot_Clms_YYYY "
                "(claims) and Avg_Spnd_Per_Dsg_Unt / _Per_Clm / _Per_Bene for 2020-2024, "
                "plus Chg_Avg_Spnd_Per_Dsg_Unt_23_24 (1-year change) and "
                "CAGR_Avg_Spnd_Per_Dsg_Unt_20_24 (5-year compound annual growth rate). "
                "Part D/Medicaid rows include per-manufacturer breakdowns (Mftr_Name; "
                "'Overall' = all manufacturers); Part B rows are keyed by HCPCS_Cd. "
                "Outlier_Flag_YYYY=1 marks values CMS flagged as outliers.",
            },
        }
