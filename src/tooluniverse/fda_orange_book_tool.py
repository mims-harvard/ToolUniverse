# fda_orange_book_tool.py

import os
import re
import threading
import zipfile
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

import requests
from .base_tool import BaseTool
from .generic_drug_name import retry_with_generic_name
from .openfda_paging import (
    is_no_match,
    past_end_note,
    read_answer,
    total_if_past_end,
)
from .tool_registry import register_tool

FDA_BASE_URL = "https://api.fda.gov"

# Patents and exclusivity come from FDA's monthly Orange Book data files, not
# from openFDA. Drugs@FDA has no patent data, and openFDA's /drug/orangebook
# endpoint keeps one use code per product-patent pair and one date per
# exclusivity code, so it drops facts the files list (FDA/openfda#225).
# The tool does not download the files. fda.gov redirects a scripted request
# for them (the default python-requests client) to an abuse-detection page, so
# a person downloads the zip from ORANGE_BOOK_PAGE_URL and sets the environment
# variable below to the zip or to the folder it was extracted into.
ORANGE_BOOK_ENV = "TOOLUNIVERSE_ORANGE_BOOK_DATA"
ORANGE_BOOK_PAGE_URL = (
    "https://www.fda.gov/drugs/drug-approvals-and-databases/orange-book-data-files"
)
_ORANGE_BOOK_FILES = ("products.txt", "patent.txt", "exclusivity.txt")
_orange_book_cache: Dict[str, Any] = {}
_orange_book_lock = threading.Lock()

# openFDA joins search clauses with a literal " AND "/" OR " (the operator must
# survive URL-encoding as a real space). Writing "+AND+" into a requests params
# dict encodes it as "%2BAND%2B", which openFDA cannot parse and answers with a
# 404 -- so the separator has to be a plain space-delimited operator.
_AND = " AND "
_OR = " OR "


_SUBMISSION_SUMMARY_KEYS = (
    "original_approval_date",
    "original_approval_status",
    "submission_count",
    "latest_submission_date",
)


def _original_submission(rows):
    """The first approval: the earliest approved ORIG, else the first ORIG.

    Drugs@FDA lists submissions in no fixed order, and an application can hold
    several ORIG rows (a tentative approval, or one per new indication).
    """
    originals = [
        row for row in rows if str(row.get("submission_type")).upper() == "ORIG"
    ]
    approved = [
        row
        for row in originals
        if row.get("submission_status") == "AP" and row.get("submission_status_date")
    ]
    if approved:
        return min(approved, key=lambda row: str(row["submission_status_date"]))
    return originals[0] if originals else None


def _ingredients(product):
    """The product's active ingredient names, upper case."""
    rows = product.get("active_ingredients") or []
    return tuple(sorted({str(row.get("name") or "").upper() for row in rows} - {""}))


def _same_ingredients(wanted, product):
    """Whether the product has exactly these ingredients, salt words aside.

    A wanted "ATORVASTATIN" also stands for "ATORVASTATIN CALCIUM"; a product
    with one more ingredient is a different drug.
    """
    names = list(_ingredients(product))
    if len(names) != len(wanted):
        return False
    for name in sorted(wanted, key=len, reverse=True):
        found = next((n for n in names if n == name or n.startswith(name + " ")), None)
        if found is None:
            return False
        names.remove(found)
    return True


def _form(product):
    """(dosage form, route) with the coating of a tablet left out."""
    form = str(product.get("dosage_form") or "").upper()
    form = re.sub(r",\s*(FILM |SUGAR )?COATED\b", "", form)
    return form, str(product.get("route") or "").upper()


def _availability(product):
    """marketed, discontinued or tentative, from Drugs@FDA's marketing status."""
    status = str(product.get("marketing_status") or "").lower()
    if "tentative" in status:
        return "tentative"
    if "discontinued" in status:
        return "discontinued"
    return "marketed" if status else "unknown"


_TE_CODES = {
    "AA": "Therapeutically equivalent: conventional dosage form not presenting bioequivalence problems",
    "AB": "Therapeutically equivalent: meets the necessary bioequivalence requirements",
    "AN": "Therapeutically equivalent: solution or powder for aerosolization",
    "AO": "Therapeutically equivalent: injectable oil solution",
    "AP": "Therapeutically equivalent: injectable aqueous solution (and certain intravenous non-aqueous solutions)",
    "AT": "Therapeutically equivalent: topical product",
    "BC": "Not rated equivalent: extended-release dosage form (capsule, injectable or tablet)",
    "BD": "Not rated equivalent: documented bioequivalence problems",
    "BE": "Not rated equivalent: delayed-release oral dosage form",
    "BN": "Not rated equivalent: product in an aerosol-nebulizer drug delivery system",
    "BP": "Not rated equivalent: potential bioequivalence problems",
    "BR": "Not rated equivalent: suppository or enema for systemic absorption",
    "BS": "Not rated equivalent: drug standard deficiencies",
    "BT": "Not rated equivalent: topical product with bioequivalence issues",
    "BX": "Not rated equivalent: data are insufficient to determine therapeutic equivalence",
    "B*": "Not rated equivalent: FDA is reviewing the earlier rating",
    "AB1, AB2, AB3 ...": "Therapeutically equivalent only to products with the same number: each number stands for a different reference drug, so AB1 and AB2 products are not interchangeable",
}


def _submission_summary(submissions):
    """The approval date and submission count for one application.

    Drugs@FDA gives the whole submission history per application and the
    availability answer needs one fact from it: when the ORIG submission was
    approved. The full history is FDA_OrangeBook_get_approval_history's job,
    so this summarises rather than copies.
    """
    rows = submissions if isinstance(submissions, list) else []
    rows = [row for row in rows if isinstance(row, dict)]
    original = _original_submission(rows)
    dates = sorted(
        str(row.get("submission_status_date"))
        for row in rows
        if row.get("submission_status_date")
    )
    return {
        "original_approval_date": (original or {}).get("submission_status_date"),
        "original_approval_status": (original or {}).get("submission_status"),
        "submission_count": len(rows),
        "latest_submission_date": dates[-1] if dates else None,
    }


@register_tool("FDAOrangeBookTool")
class FDAOrangeBookTool(BaseTool):
    """
    FDA Orange Book and Drugs@FDA tool for drug approval information.

    Provides:

    - Drug approval history
    - Patent information
    - Exclusivity dates
    - Therapeutic equivalence (TE) codes
    - Generic availability
    - Regulatory review documents
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])

    @retry_with_generic_name
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to operation handler."""
        operation = arguments.get("operation")
        # Auto-fill operation from tool config const if not provided by user
        if not operation:
            operation = self.get_schema_const_operation()

        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}

        if operation == "search_drug":
            operation_result = self._search_drug(arguments)
        elif operation == "get_approval_history":
            operation_result = self._get_approval_history(arguments)
        elif operation == "get_patent_info":
            operation_result = self._get_patent_info(arguments)
        elif operation == "get_exclusivity":
            operation_result = self._get_exclusivity(arguments)
        elif operation == "check_generic_availability":
            operation_result = self._check_generic_availability(arguments)
        elif operation == "get_te_code":
            operation_result = self._get_te_code(arguments)
        else:
            return {"status": "error", "error": f"Unknown operation: {operation}"}

        return self._with_data_payload(operation_result)

    def _with_data_payload(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """Ensure successful operation responses include a standardized data wrapper."""
        if not isinstance(result, dict):
            return {"status": "success", "data": {"value": result}, "value": result}

        if result.get("status") != "success":
            return result

        if "data" in result:
            return result

        data = {k: v for k, v in result.items() if k != "status"}
        return {"status": "success", "data": data}

    @staticmethod
    def _identifiers(record: Dict[str, Any]) -> Dict[str, Any]:
        """The codes a Drugs@FDA record is joined to the rest of the world by.

        Every record carries an `openfda` block -- the NDC product and package
        codes, RxCUI, UNII, the SPL set id, the substance and manufacturer
        names -- and none of it reached the caller. Without the NDCs an
        approval cannot be matched to a billing claim or a drug shortage
        notice, and without the SPL set id it cannot be matched to the label.
        """
        openfda = record.get("openfda") or {}
        keys = (
            "product_ndc",
            "package_ndc",
            "rxcui",
            "unii",
            "spl_id",
            "spl_set_id",
            "substance_name",
            "manufacturer_name",
            "product_type",
            "route",
            "brand_name",
            "generic_name",
        )
        return {key: openfda.get(key) for key in keys if key in openfda}

    @staticmethod
    def _openfda_get(params: Dict[str, Any]) -> Dict[str, Any]:
        """GET Drugs@FDA, translating openFDA's "404 == zero matches" convention.

        openFDA answers a well-formed query that matches nothing with HTTP 404 and
        a body of {"error": {"code": "NOT_FOUND", ...}} rather than an empty 200
        (verified live: /drug/drugsfda.json?search=products.active_ingredients.name:
        "Quviviq" -> 404 {"error":{"code":"NOT_FOUND","message":"No matches
        found!"}}). Reporting that as a transport failure makes "no such product"
        indistinguishable from "the API is down", so an explicit NOT_FOUND body is
        translated into an empty result set. A 404 *without* that body is still a
        real error, so a genuinely missing endpoint is not silently swallowed.
        A page past the last match gets the same 404; it keeps the real total.
        """

        def ask(query):
            return read_answer(
                requests.get(
                    f"{FDA_BASE_URL}/drug/drugsfda.json", params=query, timeout=30
                )
            )

        body = ask(params)
        if is_no_match(body):
            total = total_if_past_end(
                params.get("skip"), lambda: ask({**params, "skip": 0, "limit": 1})
            )
            return {"results": [], "meta": {"results": {"total": total or 0}}}
        return body

    def _search_drug(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for drugs by brand name, generic name, or application number."""
        try:
            # Build search query
            search_terms = []

            if arguments.get("brand_name"):
                search_terms.append(f'products.brand_name:"{arguments["brand_name"]}"')

            if arguments.get("generic_name"):
                search_terms.append(
                    f'products.active_ingredients.name:"{arguments["generic_name"]}"'
                )

            # Feature-81B-004: drug_name is the caller-friendly "name of any kind"
            # parameter this tool's description advertises ("by brand name, generic
            # name, or application number"). It used to be a plain alias for
            # generic_name, which meant a brand name passed here searched only the
            # active-ingredient field and could never match. It now matches either
            # field, so the parameter behaves the way its name reads.
            drug_name = arguments.get("drug_name")
            if drug_name:
                search_terms.append(
                    f'(products.brand_name:"{drug_name}"'
                    f'{_OR}products.active_ingredients.name:"{drug_name}")'
                )

            # Internal: every ingredient of one combination product.
            for name in arguments.get("all_ingredients") or []:
                search_terms.append(f'products.active_ingredients.name:"{name}"')

            if arguments.get("application_number"):
                search_terms.append(
                    f'application_number:"{arguments["application_number"]}"'
                )

            if not search_terms:
                return {
                    "status": "error",
                    "error": (
                        "Must provide at least one of: brand_name, generic_name, "
                        "drug_name, or application_number"
                    ),
                }

            search_query = _AND.join(search_terms)
            limit = min(int(arguments.get("limit", 10)), 100)
            offset = max(0, int(arguments.get("offset", 0)))

            params = {"search": search_query, "limit": limit, "skip": offset}

            data = self._openfda_get(params)
            results = data.get("results", [])

            # Extract key information
            drugs = []
            for result in results:
                drug_info = {
                    "application_number": result.get("application_number"),
                    "sponsor_name": result.get("sponsor_name"),
                    "identifiers": self._identifiers(result),
                    "products": [],
                    # When the application was approved. Drugs@FDA sends the
                    # whole submission history with every search result --
                    # 284 rows across one availability check -- and the row
                    # carried none of it, so "a generic exists" could not be
                    # told from "a generic was approved in 2015".
                    **_submission_summary(result.get("submissions")),
                }

                for product in result.get("products", []):
                    product_info = {
                        "brand_name": product.get("brand_name"),
                        "active_ingredients": product.get("active_ingredients", []),
                        "dosage_form": product.get("dosage_form"),
                        "route": product.get("route"),
                        "marketing_status": product.get("marketing_status"),
                        "reference_drug": product.get("reference_drug"),
                        "te_code": product.get("te_code"),
                        # Which product of the application this is, and
                        # whether it is the reference standard that generics
                        # are tested against -- a different thing from
                        # `reference_drug`.
                        "product_number": product.get("product_number"),
                        "reference_standard": product.get("reference_standard"),
                    }
                    drug_info["products"].append(product_info)

                drugs.append(drug_info)

            total = data.get("meta", {}).get("results", {}).get("total", 0)
            next_offset = offset + len(drugs)
            has_more = next_offset < total
            payload = {
                "status": "success",
                "drugs": drugs,
                "count": len(drugs),
                "returned": len(drugs),
                "offset": offset,
                "total": total,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
            }
            if not drugs and total:
                payload["note"] = past_end_note(
                    "offset", offset, total, "Drugs@FDA records"
                )
            elif not drugs:
                payload["note"] = (
                    "No Drugs@FDA records matched this query. This is an empty "
                    "result, not an API failure. Check spelling, or try the other "
                    "name form (brand_name vs generic_name)."
                )
            return payload

        except requests.exceptions.Timeout:
            return {"status": "error", "error": "Request timeout after 30s"}
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"HTTP {e.response.status_code}: {str(e)}",
            }
        except Exception as e:
            return {"status": "error", "error": f"Search failed: {str(e)}"}

    def _get_approval_history(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get approval history and submission details for an application."""
        try:
            app_number = arguments.get("application_number")
            if not app_number:
                return {
                    "status": "error",
                    "error": "Missing required parameter: application_number",
                }

            # Drugs@FDA stores the application number only as NDA020702 /
            # ANDA078394 / BLA125514. The sibling Orange Book tools accept
            # 'NDA021695', 'N021695' and '021695' alike, and this one answered
            # the Orange Book's own 'N020702' with "No application found" --
            # an existing application reported as missing. Every full form the
            # short one can mean is asked for at once.
            forms = self._application_number_forms(app_number)
            if forms is None:
                return {
                    "status": "error",
                    "error": f"Unrecognized application_number {app_number!r}; "
                    "use a form like NDA021695, N021695 or 021695.",
                }
            search = " OR ".join(f'application_number:"{f}"' for f in forms)
            data = self._openfda_get({"search": search, "limit": 5})
            results = data.get("results", [])

            if not results:
                return {
                    "status": "error",
                    "error": f"No application found for {app_number}"
                    + (
                        f" (asked Drugs@FDA for {', '.join(forms)})"
                        if forms != [str(app_number).strip().upper()]
                        else ""
                    ),
                }

            result = results[0]
            others = [
                r.get("application_number")
                for r in results[1:]
                if r.get("application_number")
            ]

            # Extract approval history
            submissions = result.get("submissions", [])
            approval_history = []

            for sub in submissions:
                submission_info = {
                    "submission_type": sub.get("submission_type"),
                    "submission_number": sub.get("submission_number"),
                    "submission_status": sub.get("submission_status"),
                    "submission_status_date": sub.get("submission_status_date"),
                    "review_priority": sub.get("review_priority"),
                    "submission_class": sub.get("submission_class_code_description"),
                    # The code behind that description, which is what the
                    # FDA's own documentation and other datasets key on.
                    "submission_class_code": sub.get("submission_class_code"),
                    "documents": [],
                }

                # Add application documents
                for doc in sub.get("application_docs", []):
                    submission_info["documents"].append(
                        {
                            "type": doc.get("type"),
                            "url": doc.get("url"),
                            "date": doc.get("date"),
                        }
                    )

                approval_history.append(submission_info)

            # Find original approval
            original_approval = _original_submission(submissions)

            return {
                "status": "success",
                # The application this history is actually about, as Drugs@FDA
                # names it, not the possibly short form that was asked for.
                "application_number": result.get("application_number") or app_number,
                "requested_application_number": str(app_number).strip(),
                "other_matching_applications": others,
                "sponsor_name": result.get("sponsor_name"),
                "original_approval_date": original_approval.get(
                    "submission_status_date"
                )
                if original_approval
                else None,
                "submissions": approval_history,
                "submission_count": len(approval_history),
                "identifiers": self._identifiers(result),
                # WHAT was approved. An approval history with no products is a
                # list of dates: the strengths, dosage forms, routes and
                # marketing status are in the same record, and the
                # therapeutic-equivalence code with them.
                "products": [
                    {
                        "product_number": product.get("product_number"),
                        "brand_name": product.get("brand_name"),
                        "active_ingredients": product.get("active_ingredients", []),
                        "dosage_form": product.get("dosage_form"),
                        "route": product.get("route"),
                        "marketing_status": product.get("marketing_status"),
                        "te_code": product.get("te_code"),
                        "reference_drug": product.get("reference_drug"),
                        "reference_standard": product.get("reference_standard"),
                    }
                    for product in (result.get("products") or [])
                    if isinstance(product, dict)
                ],
            }

        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"API request failed: {str(e)}"}
        except Exception as e:
            return {
                "status": "error",
                "error": f"Failed to get approval history: {str(e)}",
            }

    @staticmethod
    def _parse_ob_date(text: str) -> Optional[str]:
        """'May 31, 2033' -> '2033-05-31'. Blank -> None; unparseable text is kept."""
        text = (text or "").strip()
        if not text:
            return None
        try:
            return datetime.strptime(text, "%b %d, %Y").date().isoformat()
        except ValueError:
            return text

    @staticmethod
    def _parse_ob_rows(raw: bytes) -> List[Dict[str, str]]:
        lines = raw.decode("latin-1").splitlines()
        header = lines[0].split("~")
        return [dict(zip(header, line.split("~"))) for line in lines[1:] if line]

    @staticmethod
    def _read_ob_source(path: Path) -> Tuple[Dict[str, bytes], List[str]]:
        """Raw bytes of the three data files and their file dates, from a zip or folder."""
        raw: Dict[str, bytes] = {}
        dates: List[str] = []
        if path.is_dir():
            for name in _ORANGE_BOOK_FILES:
                member = next(
                    (f for f in path.iterdir() if f.name.lower() == name), None
                )
                if member is None:
                    raise ValueError(f"{name} not found in {path}")
                raw[name] = member.read_bytes()
                dates.append(date.fromtimestamp(member.stat().st_mtime).isoformat())
            return raw, dates
        with zipfile.ZipFile(path) as zf:
            for name in _ORANGE_BOOK_FILES:
                info = next(
                    (i for i in zf.infolist() if i.filename.lower().endswith(name)),
                    None,
                )
                if info is None:
                    raise ValueError(f"{name} not found in {path}")
                raw[name] = zf.read(info)
                dates.append(datetime(*info.date_time).date().isoformat())
        return raw, dates

    def _load_orange_book(self) -> Dict[str, Any]:
        """Index the local Orange Book data files.

        The index is cached per process and rebuilt when the file or folder changes.
        """
        configured = os.environ.get(ORANGE_BOOK_ENV, "").strip()
        if not configured:
            raise FileNotFoundError(
                f"{ORANGE_BOOK_ENV} is not set; download the Orange Book data files "
                f"zip from {ORANGE_BOOK_PAGE_URL} and set {ORANGE_BOOK_ENV} to the "
                "zip or to the folder it was extracted into"
            )
        path = Path(configured).expanduser()
        if not path.exists():
            raise FileNotFoundError(
                f"{ORANGE_BOOK_ENV} points to {path}, which does not exist"
            )
        with _orange_book_lock:
            # A folder's own mtime misses files overwritten in place.
            members = sorted(path.iterdir()) if path.is_dir() else [path]
            stamp = (str(path), tuple(m.stat().st_mtime_ns for m in members))
            cached = _orange_book_cache.get("data")
            if cached and cached["stamp"] == stamp:
                return cached

            raw, dates = self._read_ob_source(path)

            products: Dict[Tuple[str, str, str], Dict[str, str]] = {}
            for row in self._parse_ob_rows(raw["products.txt"]):
                key = (row["Appl_Type"], row["Appl_No"], row["Product_No"])
                products[key] = row

            patents: Dict[Tuple[str, str, str], Dict[Tuple[str, str], Dict]] = {}
            for row in self._parse_ob_rows(raw["patent.txt"]):
                key = (row["Appl_Type"], row["Appl_No"], row["Product_No"])
                patent_no = row["Patent_No"]
                expires = self._parse_ob_date(row["Patent_Expire_Date_Text"])
                # One file row per use code: fold them into one patent entry.
                entry = patents.setdefault(key, {}).setdefault(
                    (patent_no, expires or ""),
                    {
                        "patent_number": patent_no,
                        "expiration_date": expires,
                        "pediatric_extension": patent_no.endswith("*PED"),
                        "drug_substance": row["Drug_Substance_Flag"] == "Y",
                        "drug_product": row["Drug_Product_Flag"] == "Y",
                        "use_codes": [],
                        "delist_requested": row["Delist_Flag"] == "Y",
                        "submission_date": self._parse_ob_date(row["Submission_Date"]),
                    },
                )
                code = row["Patent_Use_Code"].strip()
                if code and code not in entry["use_codes"]:
                    entry["use_codes"].append(code)

            exclusivity: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
            for row in self._parse_ob_rows(raw["exclusivity.txt"]):
                key = (row["Appl_Type"], row["Appl_No"], row["Product_No"])
                item = {
                    "code": row["Exclusivity_Code"],
                    "expiration_date": self._parse_ob_date(row["Exclusivity_Date"]),
                }
                if item not in exclusivity.setdefault(key, []):
                    exclusivity[key].append(item)

            data = {
                "stamp": stamp,
                "products": products,
                "patents": patents,
                "exclusivity": exclusivity,
                "source": {
                    "name": "FDA Orange Book data files",
                    "path": str(path),
                    "page": ORANGE_BOOK_PAGE_URL,
                    "files_dated": max(dates),
                },
            }
            _orange_book_cache["data"] = data
            return data

    @classmethod
    def _application_number_forms(cls, value: Any) -> Optional[List[str]]:
        """Every full Drugs@FDA application number a caller's form can mean.

        Drugs@FDA stores NDA020702 / ANDA078394 / BLA125514 only. 'N020702' is
        the Orange Book's own spelling of NDA020702, 'A078394' of ANDA078394,
        and a bare '020702' could be any of the three. None when the value is
        no application number at all -- openFDA answers such a search with
        HTTP 400, which reads as an outage rather than a typo.
        """
        raw = str(value or "").strip().upper()
        # BLA is Drugs@FDA's own prefix and has no Orange Book letter, so it is
        # read here rather than in _parse_application_number, which serves the
        # Orange Book data files where biologics do not appear.
        match = re.fullmatch(r"(NDA|ANDA|BLA|N|A|B)?\s*-?\s*0*(\d{1,6})", raw)
        if not match:
            return None
        digits = match.group(2).zfill(6)
        prefixes = {
            "NDA": ["NDA"],
            "N": ["NDA"],
            "ANDA": ["ANDA"],
            "A": ["ANDA"],
            "BLA": ["BLA"],
            "B": ["BLA"],
        }.get(match.group(1), ["NDA", "ANDA", "BLA"])
        forms = [prefix + digits for prefix in prefixes]
        return forms if raw in forms else [raw, *forms]

    @staticmethod
    def _parse_application_number(value: str) -> Optional[Tuple[Optional[str], str]]:
        """'NDA021695', 'N021695', '021695' or '21695' -> ('N'|'A'|None, '021695')."""
        match = re.fullmatch(
            r"(NDA|ANDA|N|A)?\s*-?\s*0*(\d{1,6})", (value or "").strip().upper()
        )
        if not match:
            return None
        prefix = match.group(1)
        appl_type = {"NDA": "N", "N": "N", "ANDA": "A", "A": "A"}.get(prefix)
        return appl_type, match.group(2).zfill(6)

    def _match_ob_products(
        self, ob: Dict[str, Any], arguments: Dict[str, Any]
    ) -> Tuple[Optional[List[Tuple[str, str, str]]], Optional[str]]:
        app_number = arguments.get("application_number")
        brand_name = (arguments.get("brand_name") or "").strip().upper()
        if not app_number and not brand_name:
            return None, "Must provide application_number or brand_name"

        parsed = None
        if app_number:
            parsed = self._parse_application_number(str(app_number))
            if parsed is None:
                return None, (
                    f"Unrecognized application_number {app_number!r}; "
                    "use a form like NDA021695, N021695 or 021695"
                )

        keys = []
        for key, row in ob["products"].items():
            if parsed and (key[1] != parsed[1] or (parsed[0] and key[0] != parsed[0])):
                continue
            if brand_name and row["Trade_Name"].strip().upper() != brand_name:
                continue
            keys.append(key)
        return sorted(keys), None

    def _ob_product_summary(self, ob: Dict[str, Any], key) -> Dict[str, Any]:
        row = ob["products"][key]
        return {
            "application_number": f"{key[0]}{key[1]}",
            "product_number": key[2],
            "trade_name": row["Trade_Name"],
            "ingredient": row["Ingredient"],
            "strength": row["Strength"],
            "applicant": row["Applicant_Full_Name"] or row["Applicant"],
            "marketing_category": row["Type"],
        }

    def _get_patent_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Patents listed in the Orange Book for each matching product."""
        try:
            ob = self._load_orange_book()
            keys, error = self._match_ob_products(ob, arguments)
            if error:
                return {"status": "error", "error": error}

            products = []
            for key in keys:
                summary = self._ob_product_summary(ob, key)
                summary["patents"] = sorted(
                    ob["patents"].get(key, {}).values(),
                    key=lambda p: (p["expiration_date"] or "", p["patent_number"]),
                )
                products.append(summary)

            payload = {
                "status": "success",
                "products": products,
                "count": len(products),
                "patent_count": sum(len(p["patents"]) for p in products),
                "source": ob["source"],
            }
            if not products:
                payload["note"] = (
                    "No Orange Book product matched. The Orange Book covers NDA and "
                    "ANDA drug products, not biologics (see the Purple Book)."
                )
            elif not payload["patent_count"]:
                payload["note"] = "No patents are listed for the matched products."
            return payload

        except Exception as e:
            return {"status": "error", "error": f"Failed to get patent info: {str(e)}"}

    def _get_exclusivity(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Exclusivity codes and expiration dates listed for each matching product."""
        try:
            ob = self._load_orange_book()
            keys, error = self._match_ob_products(ob, arguments)
            if error:
                return {"status": "error", "error": error}

            products = []
            for key in keys:
                summary = self._ob_product_summary(ob, key)
                summary["exclusivity"] = sorted(
                    ob["exclusivity"].get(key, []),
                    key=lambda x: (x["expiration_date"] or "", x["code"]),
                )
                products.append(summary)

            payload = {
                "status": "success",
                "products": products,
                "count": len(products),
                "exclusivity_count": sum(len(p["exclusivity"]) for p in products),
                "source": ob["source"],
            }
            if not products:
                payload["note"] = (
                    "No Orange Book product matched. The Orange Book covers NDA and "
                    "ANDA drug products, not biologics (see the Purple Book)."
                )
            elif not payload["exclusivity_count"]:
                payload["note"] = "No exclusivity is listed for the matched products."
            return payload

        except Exception as e:
            return {"status": "error", "error": f"Failed to get exclusivity: {str(e)}"}

    def _check_generic_availability(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Check if generic versions are approved/available."""
        try:
            brand_name = arguments.get("brand_name")
            generic_name = arguments.get("generic_name") or arguments.get("drug_name")

            if not brand_name and not generic_name:
                return {
                    "status": "error",
                    "error": "Must provide brand_name, generic_name, or drug_name",
                }

            # Step 1: search every Drugs@FDA application page. The old
            # fixed limit=100 undercounted common ingredients (IBUPROFEN has
            # 272 matching applications) while presenting generic/reference
            # counts as complete.
            search_result = self._search_all_drugs(arguments)
            if search_result.get("status") != "success":
                return search_result

            drugs = search_result.get("drugs", [])

            # Step 2: decide which drug is meant: its full set of ingredients
            # and, for a brand, its dosage forms. An ANDA for metformin alone
            # is not a generic of Janumet (metformin + sitagliptin), and an
            # albuterol tablet is not a generic of an albuterol inhaler.
            wanted = set()
            forms = set()
            if brand_name:
                key = str(brand_name).strip().upper()
                products = [p for d in drugs for p in d.get("products", [])]
                named = [
                    p for p in products if str(p.get("brand_name") or "").upper() == key
                ] or products
                wanted = {_ingredients(p) for p in named} - {()}
                forms = {_form(p) for p in named if p.get("dosage_form")}
                seen = {d["application_number"] for d in drugs}
                for ingredients in sorted(wanted):
                    more = self._search_all_drugs(
                        {"all_ingredients": list(ingredients)}
                    )
                    if more.get("status") != "success":
                        return more
                    for d in more.get("drugs", []):
                        if d["application_number"] not in seen:
                            drugs.append(d)
                            seen.add(d["application_number"])
            else:
                asked = (str(generic_name).strip().upper(),)
                if any(
                    _same_ingredients(asked, p)
                    for d in drugs
                    for p in d.get("products", [])
                ):
                    wanted = {asked}

            def is_drug(product):
                return not wanted or any(_same_ingredients(w, product) for w in wanted)

            # Categorize one record per application number. FDA's
            # products.reference_drug flag identifies reference listed drugs;
            # it does NOT mean every other product is a generic. Generic drug
            # approvals are Abbreviated New Drug Applications (ANDAs), so use
            # the application type rather than deriving a false classification
            # from reference_drug != "Yes".
            reference_drugs = []
            generic_drugs = []
            other_ingredients = []
            other_forms = []

            for drug in drugs:
                app_num = drug.get("application_number", "")
                is_anda = str(app_num).upper().startswith("ANDA")
                all_products = drug.get("products", [])
                products = [p for p in all_products if is_drug(p)]
                if all_products and not products:
                    other_ingredients.append((app_num, all_products[0]))
                    continue
                reference_product = next(
                    (p for p in products if p.get("reference_drug") == "Yes"),
                    None,
                )
                if reference_product is not None:
                    reference_drugs.append(
                        {
                            "application_number": app_num,
                            "brand_name": reference_product.get("brand_name"),
                            "sponsor": drug.get("sponsor_name"),
                            "marketing_status": reference_product.get(
                                "marketing_status"
                            ),
                            **{key: drug.get(key) for key in _SUBMISSION_SUMMARY_KEYS},
                        }
                    )

                if not is_anda:
                    continue
                if forms and products:
                    same_form = [p for p in products if _form(p) in forms]
                    if not same_form:
                        other_forms.append((app_num, products[0]))
                        continue
                    products = same_form
                # The application's best product speaks for it: one marketed
                # strength is enough, whatever happened to the others.
                order = ("marketed", "unknown", "discontinued", "tentative")
                product = min(
                    products, key=lambda p: order.index(_availability(p)), default={}
                )
                generic_drugs.append(
                    {
                        "application_number": app_num,
                        "brand_name": product.get("brand_name") or "Generic",
                        "sponsor": drug.get("sponsor_name"),
                        "marketing_status": product.get("marketing_status"),
                        "te_code": product.get("te_code"),
                        "availability": _availability(product),
                        "dosage_form": product.get("dosage_form"),
                        "route": product.get("route"),
                        # When the ANDA was approved, carried down from
                        # the search row.
                        **{key: drug.get(key) for key in _SUBMISSION_SUMMARY_KEYS},
                    }
                )

            counts = Counter(row["availability"] for row in generic_drugs)
            available = counts["marketed"] + counts["unknown"] > 0
            notes = []
            if available:
                notes.append(
                    "Drugs@FDA's marketing status shows approval, not launch: a "
                    "patent settlement can still keep an approved generic off "
                    "the market."
                )
            if generic_drugs and not available:
                notes.append(
                    f"No generic is on the market: of {len(generic_drugs)} "
                    f"application(s), {counts['tentative']} have only a tentative "
                    f"approval (blocked by a patent or exclusivity) and "
                    f"{counts['discontinued']} are discontinued."
                )
            if any(
                str(d.get("application_number")).upper().startswith("BLA")
                for d in drugs
            ):
                notes.append(
                    "At least one product is a biologic (BLA). Biologics have "
                    "biosimilars, not generics: see FDAPurpleBook_search_products."
                )
            if other_forms:
                notes.append(
                    f"{len(other_forms)} generic application(s) with the same "
                    "ingredients in another dosage form or route are not counted; "
                    "see other_dosage_forms."
                )

            return {
                "status": "success",
                "reference_drugs": reference_drugs,
                "reference_count": len(reference_drugs),
                "generic_drugs": generic_drugs,
                "generic_count": len(generic_drugs),
                "generics_available": available,
                "marketed_generic_count": counts["marketed"],
                "tentative_generic_count": counts["tentative"],
                "discontinued_generic_count": counts["discontinued"],
                "matched_ingredients": [list(names) for names in sorted(wanted)],
                "other_dosage_forms": [
                    {
                        "application_number": app_num,
                        "dosage_form": product.get("dosage_form"),
                        "route": product.get("route"),
                        "marketing_status": product.get("marketing_status"),
                    }
                    for app_num, product in other_forms
                ],
                "excluded_other_ingredients": len(other_ingredients),
                "notes": notes,
                "applications_scanned": len(drugs),
                "counts_complete": True,
                "submission_history_tool": (
                    "FDA_OrangeBook_get_approval_history returns every "
                    "submission for one application_number; the rows here "
                    "carry the original approval date and the submission "
                    "count only."
                ),
                "classification_criteria": {
                    "generic": (
                        "application_number starts with ANDA (Abbreviated New "
                        "Drug Application), the same active ingredients and, "
                        "for a brand, the same dosage form and route"
                    ),
                    "generics_available": (
                        "at least one such product is neither discontinued nor "
                        "only tentatively approved. Drugs@FDA records approval, "
                        "not what a pharmacy has in stock"
                    ),
                    "reference": (
                        "at least one Drugs@FDA product has reference_drug='Yes'"
                    ),
                    "counts_nonexclusive": (
                        "An ANDA application can also be designated a reference "
                        "drug; reference_count and generic_count need not sum to "
                        "applications_scanned."
                    ),
                },
            }

        except Exception as e:
            return {
                "status": "error",
                "error": f"Failed to check generic availability: {str(e)}",
            }

    def _search_all_drugs(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Retrieve every application for one Drugs@FDA search."""
        base_arguments = {
            k: v
            for k, v in arguments.items()
            if k not in ("operation", "limit", "offset")
        }
        offset = 0
        drugs: List[Dict[str, Any]] = []
        seen_apps = set()

        while True:
            page = self._search_drug({**base_arguments, "limit": 100, "offset": offset})
            if page.get("status") != "success":
                return {
                    "status": "error",
                    "error": (
                        "Could not compute complete generic availability because "
                        f"a Drugs@FDA page failed: {page.get('error', 'unknown error')}"
                    ),
                }
            for drug in page.get("drugs", []):
                app_num = drug.get("application_number")
                if app_num not in seen_apps:
                    seen_apps.add(app_num)
                    drugs.append(drug)

            if not page.get("has_more"):
                return {
                    "status": "success",
                    "drugs": drugs,
                    "total": page.get("total", len(drugs)),
                }
            next_offset = page.get("next_offset")
            if next_offset is None or next_offset <= offset or next_offset > 25000:
                return {
                    "status": "error",
                    "error": (
                        "Could not compute complete generic availability within "
                        "the openFDA paging range."
                    ),
                }
            offset = next_offset

    def _get_te_code(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get therapeutic equivalence (TE) code information."""
        try:
            brand_name = arguments.get("brand_name")
            generic_name = arguments.get("generic_name")

            if not brand_name and not generic_name:
                return {
                    "status": "error",
                    "error": "Must provide brand_name or generic_name",
                }

            # Search for products
            search_result = self._search_all_drugs(arguments)
            if search_result.get("status") != "success":
                return search_result

            drugs = search_result.get("drugs", [])
            limit = max(1, int(arguments.get("limit") or 50))
            offset = max(0, int(arguments.get("offset") or 0))

            # Extract TE codes
            te_codes = []
            uncoded = 0
            for drug in drugs:
                for product in drug.get("products", []):
                    te_code = product.get("te_code")
                    if not te_code:
                        uncoded += 1
                    else:
                        te_codes.append(
                            {
                                "brand_name": product.get("brand_name"),
                                "te_code": te_code,
                                "application_number": drug.get("application_number"),
                                "interpretation": self._interpret_te_code(te_code),
                                "reference_drug": product.get("reference_drug"),
                                # A TE code applies to a PRODUCT, not to a
                                # brand: "AB" for the 80 mg tablet says
                                # nothing about the oral solution of the same
                                # name. The row named the brand and the code
                                # and left out which product they belong to.
                                "product_number": product.get("product_number"),
                                "dosage_form": product.get("dosage_form"),
                                "route": product.get("route"),
                                "active_ingredients": product.get(
                                    "active_ingredients", []
                                ),
                                "marketing_status": product.get("marketing_status"),
                                "reference_standard": product.get("reference_standard"),
                                "sponsor_name": drug.get("sponsor_name"),
                                "identifiers": drug.get("identifiers"),
                            }
                        )

            page = te_codes[offset : offset + limit]
            return {
                "status": "success",
                "te_codes": page,
                "count": len(page),
                "total": len(te_codes),
                "offset": offset,
                "has_more": offset + len(page) < len(te_codes),
                "next_offset": (
                    offset + len(page) if offset + len(page) < len(te_codes) else None
                ),
                "products_by_code": dict(
                    Counter(row["te_code"] for row in te_codes).most_common()
                ),
                "products_without_code": uncoded,
                "applications_scanned": len(drugs),
                "te_code_guide": dict(_TE_CODES),
            }

        except Exception as e:
            return {"status": "error", "error": f"Failed to get TE code: {str(e)}"}

    def _interpret_te_code(self, te_code: str) -> str:
        """Interpret TE code meaning."""
        if not te_code:
            return "No TE code assigned"

        first_letter = te_code[0]

        if re.search(r"AB\d", te_code):
            return (
                f"Therapeutically equivalent only to products that also carry "
                f"{te_code}: each number stands for a different reference drug"
            )
        if first_letter == "A":
            return "Therapeutically equivalent - Products expected to have same clinical effect and safety profile"
        elif first_letter == "B":
            return "NOT therapeutically equivalent - Products may not have same clinical effect or may have different safety profiles"
        else:
            return f"Unknown TE code: {te_code}"
