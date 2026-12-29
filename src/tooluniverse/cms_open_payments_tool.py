# cms_open_payments_tool.py
"""
CMS Open Payments tool for ToolUniverse.

Open Payments is the "Sunshine Act" database of payments and transfers of
value from drug and device manufacturers to US physicians and teaching
hospitals: consulting fees, meals, travel, research support, and
ownership interests, itemized by recipient, company, and associated
product. ToolUniverse had no health-economics / conflict-of-interest layer
at all.

The dataset is row-level (tens of millions of records across 2019-2025)
behind a DKAN datastore query API. Only a few columns are indexed
(covered_recipient_npi; applicable_manufacturer_or_applicable_gpo_making_
payment_id; record_id): filtering on those returns in 1-3 seconds, but an
equivalent exact-match filter on an unindexed text column like a
recipient's last name or a manufacturer's name takes roughly 25 seconds,
confirmed by direct measurement, and a LIKE/partial-match query on those
same columns exceeded a 60-second timeout entirely. Only exact-match
lookups are exposed here, and name-based lookups are documented as slow.

API: https://openpaymentsdata.cms.gov/api/1
No authentication required.
"""

from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

DATASTORE_URL = "https://openpaymentsdata.cms.gov/api/1/datastore/query"

# General Payment Data dataset identifiers, one per program year.
_YEAR_DATASETS = {
    2019: "4e54dd6c-30f8-4f86-86a7-3c109a89528e",
    2020: "a08c4b30-5cf3-4948-ad40-36f404619019",
    2021: "0380bbeb-aea1-58b6-b708-829f92a48202",
    2022: "df01c2f8-dc1f-4e79-96cb-8208beaf143c",
    2023: "fb3a65aa-c901-4a38-a813-b04b00dfa2a9",
    2024: "e6b17c6a-2534-4207-a4a1-6746a14911ff",
    2025: "fb0b1734-1410-429d-92f6-3f4b35218e5e",
}
_DEFAULT_YEAR = 2024


def _associated_products(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every product tied to a payment, not only the first.

    Open Payments records up to five associated drugs, biologicals or devices
    per payment in parallel columns -- `name_of_drug_or_biological_or_device_
    or_medical_supply_1` .. `_5` -- each with its own kind and therapeutic
    area. The summary read only `_1`, so a payment naming several products
    reported one and dropped the rest in silence, and the kept name carried no
    indication of whether it was a drug or a device.
    """
    products: List[Dict[str, Any]] = []
    for i in range(1, 6):
        name = row.get(f"name_of_drug_or_biological_or_device_or_medical_supply_{i}")
        if not name:
            continue
        products.append(
            {
                "name": name,
                "type": row.get(
                    f"indicate_drug_or_biological_or_device_or_medical_supply_{i}"
                )
                or None,
                "therapeutic_area": row.get(f"product_category_or_therapeutic_area_{i}")
                or None,
                "covered": row.get(f"covered_or_noncovered_indicator_{i}") or None,
            }
        )
    return products


def _summarize(row: Dict[str, Any]) -> Dict[str, Any]:
    """Condense one Open Payments record to its scientifically useful fields."""
    return {
        "record_id": row.get("record_id"),
        "recipient_name": " ".join(
            p
            for p in (
                row.get("covered_recipient_first_name"),
                row.get("covered_recipient_last_name"),
            )
            if p
        )
        or row.get("teaching_hospital_name"),
        "recipient_npi": row.get("covered_recipient_npi") or None,
        # CMS's own stable key for the recipient. A name is ambiguous and an
        # NPI is absent for a teaching hospital, so the profile id is what
        # joins a physician's payments across program years -- and it is the
        # id the Open Payments site itself uses in its URLs.
        "recipient_profile_id": row.get("covered_recipient_profile_id") or None,
        # Whether CMS added, changed or republished this record unchanged in
        # the publication being read.
        "change_type": row.get("change_type"),
        "recipient_type": row.get("covered_recipient_type"),
        "recipient_specialty": row.get("covered_recipient_specialty_1") or None,
        "recipient_city": row.get("recipient_city") or None,
        "recipient_state": row.get("recipient_state"),
        "manufacturer_name": row.get(
            "applicable_manufacturer_or_applicable_gpo_making_payment_name"
        ),
        "manufacturer_id": row.get(
            "applicable_manufacturer_or_applicable_gpo_making_payment_id"
        ),
        "total_amount_usd": row.get("total_amount_of_payment_usdollars"),
        # The amount is a per-record total; without the count of payments it
        # bundles, a single figure cannot be read as one payment or as many.
        "number_of_payments": row.get("number_of_payments_included_in_total_amount"),
        "date_of_payment": row.get("date_of_payment"),
        "payment_publication_date": row.get("payment_publication_date"),
        "nature_of_payment": row.get("nature_of_payment_or_transfer_of_value"),
        # Cash vs in-kind goods/services: as basic a descriptor of a transfer
        # of value as its nature, and the row dropped it.
        "form_of_payment": row.get("form_of_payment_or_transfer_of_value"),
        # Whether the recipient or their immediate family holds an ownership or
        # investment interest in the paying company -- one of the categories
        # this tool exists to surface.
        "physician_ownership_indicator": row.get("physician_ownership_indicator"),
        # Whether the recipient disputed this payment in the publication; an
        # undisputed and a disputed figure are not the same evidence.
        "dispute_status": row.get("dispute_status_for_publication"),
        "related_product_indicator": row.get("related_product_indicator"),
        "associated_product": row.get(
            "name_of_drug_or_biological_or_device_or_medical_supply_1"
        )
        or None,
        # The first associated product alone drops the other four a payment can
        # name, along with each product's kind and therapeutic area.
        "associated_products": _associated_products(row),
        "program_year": row.get("program_year"),
    }


@register_tool("CMSOpenPaymentsTool")
class CMSOpenPaymentsTool(BaseTool):
    """
    Tool for querying CMS Open Payments, the "Sunshine Act" database of
    payments from drug/device manufacturers to physicians and teaching
    hospitals.

    Supports exact-match lookup by recipient NPI or name, or by
    manufacturer id or name, for one program year.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "search_payments"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Open Payments lookup."""
        try:
            if self.operation == "search_payments":
                return self._search_payments(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Open Payments request timed out after "
                f"{self.timeout}s. Exact NPI or manufacturer_id lookups are "
                "fast; name-based lookups can take ~25s.",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to CMS Open Payments. Check network.",
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {
                "status": "error",
                "error": f"Open Payments returned HTTP {code}",
            }
        except ValueError:
            return {
                "status": "error",
                "error": "Open Payments returned a non-JSON response",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error querying Open Payments: {str(e)}",
            }

    def _search_payments(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search one program year's payments by recipient or manufacturer."""
        npi = (arguments.get("npi") or "").strip()
        recipient_last_name = (arguments.get("recipient_last_name") or "").strip()
        manufacturer_id = (arguments.get("manufacturer_id") or "").strip()
        manufacturer_name = (arguments.get("manufacturer_name") or "").strip()

        if not any((npi, recipient_last_name, manufacturer_id, manufacturer_name)):
            return {
                "status": "error",
                "error": "Provide one of: npi, recipient_last_name, "
                "manufacturer_id, or manufacturer_name. npi and "
                "manufacturer_id are exact, indexed, and fast; the name "
                "fields are exact-match only and take roughly 25s.",
            }

        # A program year this tool cannot serve must not be answered with a
        # different year's payments: the amounts, companies and dates would all
        # belong to a year the caller never asked about, and only a reader who
        # cross-checked metadata.program_year would notice.
        raw_year = arguments.get("program_year")
        if raw_year is None or (isinstance(raw_year, str) and not raw_year.strip()):
            year = _DEFAULT_YEAR
        else:
            if isinstance(raw_year, bool):
                year = None
            elif isinstance(raw_year, int):
                year = raw_year
            else:
                try:
                    year = int(str(raw_year).strip())
                except ValueError:
                    year = None
            if year not in _YEAR_DATASETS:
                known = ", ".join(str(y) for y in sorted(_YEAR_DATASETS))
                return {
                    "status": "error",
                    "error": f"Open Payments program year {raw_year!r} is not "
                    f"available through this tool. General Payment Data is "
                    f"published per program year; the years served here are: "
                    f"{known}. No payments were returned (an earlier release of "
                    "this tool answered an out-of-range year with "
                    f"{_DEFAULT_YEAR} data).",
                }
        dataset_id = _YEAR_DATASETS[year]

        limit = arguments.get("limit")
        if not isinstance(limit, int) or limit <= 0:
            limit = 25
        limit = min(limit, 100)

        if npi:
            field, value = "covered_recipient_npi", npi
        elif manufacturer_id:
            field, value = (
                "applicable_manufacturer_or_applicable_gpo_making_payment_id",
                manufacturer_id,
            )
        elif recipient_last_name:
            field, value = "covered_recipient_last_name", recipient_last_name
        else:
            field, value = (
                "applicable_manufacturer_or_applicable_gpo_making_payment_name",
                manufacturer_name,
            )

        params = {
            "conditions[0][property]": field,
            "conditions[0][value]": value,
            "conditions[0][operator]": "=",
            "limit": limit,
        }
        response = requests.get(
            f"{DATASTORE_URL}/{dataset_id}/0", params=params, timeout=self.timeout
        )
        response.raise_for_status()
        payload = response.json()
        results = payload.get("results") or []

        if not results:
            return {
                "status": "error",
                "error": f"No Open Payments records for {field}='{value}' in "
                f"program year {year}.",
            }

        rows = [_summarize(r) for r in results]

        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "program_year": year,
                "matched_field": field,
                "matched_value": value,
                "total_matching": payload.get("count"),
                "returned": len(rows),
                "note": "Amounts are per individual payment record, not "
                "aggregated across a recipient's or manufacturer's total.",
                "source": "CMS Open Payments",
            },
        }
