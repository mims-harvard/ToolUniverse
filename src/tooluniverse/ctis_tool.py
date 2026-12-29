"""
EU CTIS tools for ToolUniverse — Clinical Trials Information System.

CTIS is the EU clinical-trials register under the Clinical Trials Regulation
(applies since 2022), the EU counterpart to ClinicalTrials.gov. These tools
search and retrieve authorized trials.

API: https://euclinicaltrials.eu/ctis-public-api  (public, no authentication, JSON)
  - POST /search           (body: pagination + searchCriteria)
  - GET  /retrieve/{ctNumber}
"""

from typing import Any, Dict, Optional, Tuple

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

CTIS_BASE = "https://euclinicaltrials.eu/ctis-public-api"
# CTIS rejects non-browser user agents on some paths.
_HEADERS = {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0 (compatible; ToolUniverse/1.0)",
}


# Maps friendly argument names to CTIS searchCriteria keys. List-valued
# CTIS filters take arrays of string codes; the rest take scalars.
#
# CTIS ignores a searchCriteria key it does not know, without an error and
# without a warning: the answer is exactly the answer to the same search with
# the key left out. Three of the keys this map used to send were such keys,
# measured live 2026-12-29 against the baseline containAll="breast cancer"
# (557 matching trials):
#
#   sent key            total     the key CTIS acts on   total
#   genderCode:[1..3]     557     gender:[1]               427
#   genderCode:["ZZZ"]    557     gender:[2]               553
#   trialRegionCode:[1]   557     trialRegion:[1]          294
#   therapeuticArea:[9]   557     therapeuticAreaCode:[4] 4168 (alone)
#   zzzBogusKey:[1]       557
#
# So "breast-cancer trials in women" and "oncology trials" were answered with
# every breast-cancer trial and every trial in CTIS, reported as a filtered
# count. The names below are the keys that were measured to change the result.
_CTIS_LIST_FILTERS = {
    "status": "status",
    "trial_phase_code": "trialPhaseCode",
    "age_group_code": "ageGroupCode",
    "gender_code": "gender",
    "therapeutic_area": "therapeuticAreaCode",
    "msc": "msc",
    "country": "msc",
    "trial_region_code": "trialRegion",
    "sponsor_type_code": "sponsorTypeCode",
}
_CTIS_SCALAR_FILTERS = {
    "medical_condition": "medicalCondition",
    "sponsor": "sponsor",
    "has_study_results": "hasStudyResults",
    "sort_by": "sortBy",
}

# CTIS trial status codes, with the label CTIS itself reports for each.
#
# Established by probing the live API: for every code below, POST /search with
# {"searchCriteria": {"status": [code]}} returns matching trials, and GET
# /retrieve/{ctNumber} on one of them reports that ctStatus label alongside
# ctPublicStatusCode == code. Codes 0 and 13+ match nothing at all.
#
# CTIS reports codes 2-5 with the single coarse label "Authorised"; the public
# API exposes no finer wording for them, so none is invented here.
_CTIS_STATUS_CODES = {
    1: "Under evaluation",
    2: "Authorised (sub-state 2)",
    3: "Authorised (sub-state 3)",
    4: "Authorised (sub-state 4)",
    5: "Authorised (sub-state 5)",
    6: "Halted",
    7: "Suspended",
    8: "Ended",
    9: "Expired",
    10: "Revoked",
    11: "Not authorised",
    12: "Cancelled",
}


# CTIS `gender`, with the label its own records carry. Measured live
# 2026-12-29: containAll "prostate cancer" with gender [1] returns 290 trials
# whose gender field reads "Male"; gender [2] returns 52 reading
# "Female, Male". 3 and above match nothing.
_CTIS_GENDER_CODES = {1: "Male", 2: "Female"}

# CTIS `ageGroupCode`, the public portal's age-range categories. Measured live
# 2026-12-29: on containAll "breast cancer", code 2 returns trials whose
# ageGroup field reads "18-64 years, 0-17 years" and code 3 trials reading
# "18-64 years, 65+ years", while code 1 (in utero) matches none of them. This
# tool's own description used to call code 2 "preterm/newborn through
# children" -- preterm newborn is a value of the separate age-range SECONDARY
# identifier, not of this facet.
_CTIS_AGE_GROUP_CODES = {
    1: "In Utero",
    2: "0-17 years",
    3: "18-64 years",
    4: "65+ years",
}

# CTIS `trialRegion`, with the public portal's own wording. Measured live:
# containAll "breast cancer" gives 294 for [1] (every returned row's
# trialRegion field reads 1) and 0 for [2]; the remaining rows read 3.
_CTIS_TRIAL_REGION_CODES = {
    1: "EEA only",
    2: "Non-EEA only",
    3: "In both EEA and non-EEA",
}

# CTIS `therapeuticAreaCode`: a position in the public portal's therapeutic
# area list, NOT the MeSH code in the label. Each entry below is
# (CTIS code, MeSH bracket code, label). The labels are the ones CTIS itself
# publishes; codes 1, 4, 33, 45, 46, 47, 56, 57 and 58 were each confirmed
# live by searching on the code and reading back the therapeuticAreas field of
# the matching trials, which is why codes 45 and 46 (MeSH G11 and G12) sit
# where the portal's published label list has a gap.
_CTIS_THERAPEUTIC_AREAS = (
    (1, "C01", "Diseases [C] - Bacterial Infections and Mycoses [C01]"),
    (2, "C02", "Diseases [C] - Virus Diseases [C02]"),
    (3, "C03", "Diseases [C] - Parasitic Diseases [C03]"),
    (4, "C04", "Diseases [C] - Neoplasms [C04]"),
    (5, "C05", "Diseases [C] - Musculoskeletal Diseases [C05]"),
    (6, "C06", "Diseases [C] - Digestive System Diseases [C06]"),
    (7, "C07", "Diseases [C] - Stomatognathic Diseases [C07]"),
    (8, "C08", "Diseases [C] - Respiratory Tract Diseases [C08]"),
    (9, "C09", "Diseases [C] - Otorhinolaryngologic Diseases [C09]"),
    (10, "C10", "Diseases [C] - Nervous System Diseases [C10]"),
    (11, "C11", "Diseases [C] - Eye Diseases [C11]"),
    (12, "C12", "Diseases [C] - Male Urogenital Diseases [C12]"),
    (
        13,
        "C13",
        "Diseases [C] - Female Urogenital Diseases and Pregnancy Complications [C13]",
    ),
    (14, "C14", "Diseases [C] - Cardiovascular Diseases [C14]"),
    (15, "C15", "Diseases [C] - Hemic and Lymphatic Diseases [C15]"),
    (
        16,
        "C16",
        "Diseases [C] - Congenital, Hereditary, and Neonatal Diseases and "
        "Abnormalities [C16]",
    ),
    (17, "C17", "Diseases [C] - Skin and Connective Tissue Diseases [C17]"),
    (18, "C18", "Diseases [C] - Nutritional and Metabolic Diseases [C18]"),
    (19, "C19", "Diseases [C] - Hormonal diseases [C19]"),
    (20, "C20", "Diseases [C] - Immune System Diseases [C20]"),
    (21, "C21", "Diseases [C] - Disorders of Environmental Origin [C21]"),
    (22, "C22", "Diseases [C] - Animal Diseases [C22]"),
    (23, "C23", "Diseases [C] - Pathological Conditions, Signs and Symptoms [C23]"),
    (24, "E01", "Analytical, Diagnostic and Therapeutic Techniques [E] - Diagnosis"),
    (25, "E02", "Analytical, Diagnostic and Therapeutic Techniques [E] - Therapeutics"),
    (
        26,
        "E03",
        "Analytical, Diagnostic and Therapeutic Techniques [E] - Anesthesia and "
        "Analgesia",
    ),
    (
        27,
        "E04",
        "Analytical, Diagnostic and Therapeutic Techniques [E] - Surgical "
        "Procedures, Operative",
    ),
    (
        28,
        "E05",
        "Analytical, Diagnostic and Therapeutic Techniques [E] - Investigative "
        "Techniques",
    ),
    (29, "E06", "Analytical, Diagnostic and Therapeutic Techniques [E] - Dentistry"),
    (
        30,
        "E07",
        "Analytical, Diagnostic and Therapeutic Techniques [E] - Equipment and "
        "Supplies",
    ),
    (31, "F01", "Psychiatry and Psychology [F] - Behavior and Behavior Mechanisms"),
    (32, "F02", "Psychiatry and Psychology [F] - Psychological Phenomena"),
    (33, "F03", "Psychiatry and Psychology [F] - Mental Disorders"),
    (
        34,
        "F04",
        "Psychiatry and Psychology [F] - Behavioral Disciplines and Activities",
    ),
    (35, "G01", "Phenomena and Processes [G] - Physical Phenomena [G01]"),
    (36, "G02", "Phenomena and Processes [G] - Physical Phenomena [G02]"),
    (37, "G03", "Phenomena and Processes [G] - Metabolism"),
    (38, "G04", "Phenomena and Processes [G] - Cell Physiological Phenomena"),
    (39, "G05", "Phenomena and Processes [G] - Genetic Phenomena"),
    (40, "G06", "Phenomena and Processes [G] - Microbiological Phenomena"),
    (41, "G07", "Phenomena and Processes [G] - Physiological processes"),
    (
        42,
        "G08",
        "Phenomena and Processes [G] - Reproductive and Urinary Physiological "
        "Phenomena",
    ),
    (
        43,
        "G09",
        "Phenomena and Processes [G] - Circulatory and Respiratory Physiological "
        "Phenomena",
    ),
    (
        44,
        "G10",
        "Phenomena and Processes [G] - Digestive System and Oral Physiological "
        "Phenomena",
    ),
    (
        45,
        "G11",
        "Phenomena and Processes [G] - Musculoskeletal and Neural Physiological "
        "Phenomena",
    ),
    (46, "G12", "Phenomena and Processes [G] - Immune system processes"),
    (47, "G13", "Phenomena and Processes [G] - Immune System Phenomena"),
    (48, "G14", "Phenomena and Processes [G] - Ocular Physiological Phenomena"),
    (49, "G15", "Phenomena and Processes [G] - Plant Physiological Phenomena"),
    (50, "G16", "Phenomena and Processes [G] - Biological Phenomena"),
    (51, "G17", "Phenomena and Processes [G] - Mathematical Concepts"),
    (52, "N01", "Health Care [N] - Population Characteristics"),
    (53, "N02", "Health Care [N] - Health Care Facilities, Manpower, and Services"),
    (54, "N03", "Health Care [N] - Health Care Economics and Organizations"),
    (55, "N04", "Health Care [N] - Health Services Administration"),
    (56, "N05", "Health Care [N] - Health Care Quality, Access, and Evaluation"),
    (57, "N06", "Health Care [N] - Environment and Public Health"),
    (58, None, "Not possible to specify"),
)

_THERAPEUTIC_AREA_BY_CODE = {
    code: label for code, _mesh, label in _CTIS_THERAPEUTIC_AREAS
}
_THERAPEUTIC_AREA_BY_NAME = {}
for _code, _mesh, _label in _CTIS_THERAPEUTIC_AREAS:
    if _mesh:
        _THERAPEUTIC_AREA_BY_NAME[_mesh.lower()] = _code
    _THERAPEUTIC_AREA_BY_NAME[_label.lower()] = _code
del _code, _mesh, _label

# CTIS `msc` is a Member State Concerned, given as an ISO 3166-1 NUMERIC
# country code. Measured live 2026-12-29 on containAll "breast cancer"
# (557 trials): "276" returns 163, "250" 256, "724" 292, "56" 144, "578" 14,
# "352" 1 -- while "DE", "DEU", "de", "Germany", "1", "10" and "80" each
# return 0, which a caller reads as "CTIS has no breast-cancer trial in
# Germany". Only the EEA states can be a Member State Concerned, so the table
# is the EEA and a value outside it is an error rather than a silent zero.
_EEA_COUNTRIES = (
    ("040", "AT", "AUT", "Austria"),
    ("056", "BE", "BEL", "Belgium"),
    ("100", "BG", "BGR", "Bulgaria"),
    ("191", "HR", "HRV", "Croatia"),
    ("196", "CY", "CYP", "Cyprus"),
    ("203", "CZ", "CZE", "Czechia"),
    ("208", "DK", "DNK", "Denmark"),
    ("233", "EE", "EST", "Estonia"),
    ("246", "FI", "FIN", "Finland"),
    ("250", "FR", "FRA", "France"),
    ("276", "DE", "DEU", "Germany"),
    ("300", "GR", "GRC", "Greece"),
    ("348", "HU", "HUN", "Hungary"),
    ("352", "IS", "ISL", "Iceland"),
    ("372", "IE", "IRL", "Ireland"),
    ("380", "IT", "ITA", "Italy"),
    ("428", "LV", "LVA", "Latvia"),
    ("438", "LI", "LIE", "Liechtenstein"),
    ("440", "LT", "LTU", "Lithuania"),
    ("442", "LU", "LUX", "Luxembourg"),
    ("470", "MT", "MLT", "Malta"),
    ("528", "NL", "NLD", "Netherlands"),
    ("578", "NO", "NOR", "Norway"),
    ("616", "PL", "POL", "Poland"),
    ("620", "PT", "PRT", "Portugal"),
    ("642", "RO", "ROU", "Romania"),
    ("703", "SK", "SVK", "Slovakia"),
    ("705", "SI", "SVN", "Slovenia"),
    ("724", "ES", "ESP", "Spain"),
    ("752", "SE", "SWE", "Sweden"),
)

_MSC_BY_NAME = {}
for _num, _a2, _a3, _name in _EEA_COUNTRIES:
    for _alias in (_num, str(int(_num)), _a2, _a3, _name):
        _MSC_BY_NAME[_alias.lower()] = _num
# Names CTIS or everyday use spells differently from the ISO short name.
_MSC_BY_NAME.update(
    {
        "czech republic": "203",
        "the netherlands": "528",
        "holland": "528",
        "greece (hellas)": "300",
    }
)
_MSC_NAMES = {num: name for num, _a2, _a3, name in _EEA_COUNTRIES}
del _num, _a2, _a3, _name, _alias


def _status_code_help() -> str:
    """Render the valid status codes and their CTIS labels for error messages."""
    return ", ".join(f"{c}={label}" for c, label in sorted(_CTIS_STATUS_CODES.items()))


def _validate_status(value: Any):
    """Validate the ``status`` argument against the CTIS status code set.

    Returns ``(codes, None)`` on success or ``(None, error_message)`` when any
    supplied value is not a documented CTIS status code.

    CTIS answers an unrecognized status value with an ordinary empty result set
    rather than an error, so an unchecked typo or a natural-language word such as
    "ongoing" would be reported to the caller as a confident, successful "there
    are no such trials". Validating here turns that silent wrong answer into an
    actionable one. Only the numeric codes are accepted: CTIS publishes no
    word-to-code vocabulary, and a hand-written alias list would be a guess that
    quietly grows stale, so words are rejected with the code list instead.
    """
    codes = []
    for item in _coerce_list(value):
        code = None
        if isinstance(item, bool):
            code = None
        elif isinstance(item, int):
            code = item
        elif isinstance(item, str) and item.strip().lstrip("+-").isdigit():
            code = int(item.strip())
        if code not in _CTIS_STATUS_CODES:
            return None, (
                f"Invalid CTIS status value {item!r}. 'status' takes CTIS numeric "
                f"trial status code(s), not free text. Valid codes: "
                f"{_status_code_help()}. Example: status=[3] or status=[3, 4]."
            )
        codes.append(code)
    return codes, None


def _as_int(item: Any) -> Optional[int]:
    """``item`` as an integer code, or None when it is not one."""
    if isinstance(item, bool):
        return None
    if isinstance(item, int):
        return item
    if isinstance(item, str) and item.strip().lstrip("+-").isdigit():
        return int(item.strip())
    return None


def _validate_codes(
    value: Any,
    codes: Dict[int, str],
    what: str,
    argument: str,
    consequence: str = (
        "CTIS ignores an unknown code on this filter instead of refusing it, so the "
        "answer would otherwise be the unfiltered result set reported as a filtered one."
    ),
):
    """Validate a list of CTIS numeric codes against ``codes``.

    Returns ``(codes, None)`` or ``(None, error_message)``. CTIS never refuses a
    value here: on ``gender``, ``trialRegion`` and ``therapeuticAreaCode`` it
    ignores the filter and answers with everything, and on ``ageGroupCode`` it
    answers with nothing. Either way an unchecked value is a confident wrong
    count, so ``consequence`` says which it would have been.
    """
    out = []
    for item in _coerce_list(value):
        code = _as_int(item)
        if code is None and isinstance(item, str):
            wanted = item.strip().lower()
            for known, label in codes.items():
                if label.lower() == wanted:
                    code = known
                    break
        if code not in codes:
            allowed = ", ".join(f"{c}={label}" for c, label in sorted(codes.items()))
            return None, (
                f"Invalid CTIS {what} value {item!r}. '{argument}' takes CTIS "
                f"numeric {what} code(s). Valid codes: {allowed}. {consequence}"
            )
        out.append(code)
    return out, None


def _validate_therapeutic_area(value: Any):
    """Validate ``therapeutic_area`` and return CTIS therapeuticAreaCode ints."""
    out = []
    for item in _coerce_list(value):
        code = _as_int(item)
        if code is None and isinstance(item, str):
            code = _THERAPEUTIC_AREA_BY_NAME.get(item.strip().lower())
        if code not in _THERAPEUTIC_AREA_BY_CODE:
            examples = ", ".join(
                f"{c}={mesh}" for c, mesh, _label in _CTIS_THERAPEUTIC_AREAS[:6] if mesh
            )
            return None, (
                f"Invalid CTIS therapeutic area {item!r}. 'therapeutic_area' takes a "
                f"CTIS therapeutic area code 1-{len(_CTIS_THERAPEUTIC_AREAS)}, or the "
                f"MeSH bracket code in its label (e.g. 'C04' for neoplasms). The code "
                f"is a position in the CTIS list, not the MeSH number: {examples}. "
                f"CTIS ignores an unknown therapeutic area filter instead of refusing "
                f"it, so the answer would otherwise be every trial in the register."
            )
        out.append(code)
    return out, None


def _validate_msc(value: Any, argument: str):
    """Validate ``msc``/``country`` and return ISO 3166-1 numeric code strings."""
    out = []
    for item in _coerce_list(value):
        key = str(item).strip().lower()
        numeric = _MSC_BY_NAME.get(key)
        if numeric is None and key.isdigit():
            numeric = _MSC_BY_NAME.get(str(int(key)))
        if numeric is None:
            return None, (
                f"Unknown CTIS Member State Concerned {item!r}. '{argument}' takes an "
                f"EEA country as its ISO 3166-1 numeric code (e.g. '276'), its "
                f"two- or three-letter code ('DE', 'DEU') or its name ('Germany'); "
                f"CTIS itself only accepts the numeric form, which this tool fills "
                f"in. Only the 30 EEA states can be a Member State Concerned: "
                f"{', '.join(sorted(_MSC_NAMES.values()))}. CTIS answers an "
                f"unrecognised code with zero trials rather than an error."
            )
        out.append(numeric)
    return out, None


def _pagination(
    arguments: Dict[str, Any],
) -> Tuple[Optional[Dict[str, int]], Optional[str]]:
    """Strictly validate CTIS's one-based page and page-size controls."""
    size = arguments.get("limit", 10)
    page = arguments.get("page", 1)
    if size is None:
        size = 10
    if page is None:
        page = 1
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= 100:
        return None, "limit must be an integer between 1 and 100"
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        return None, "page must be a positive integer (CTIS pages are one-based)"
    return {"page": page, "size": size}, None


def _coerce_list(value: Any) -> list:
    """Normalize a filter value to a list (CTIS list filters expect arrays)."""
    if value is None:
        return []
    if isinstance(value, list):
        return [v for v in value if v not in (None, "")]
    return [value]


def _build_search_criteria(arguments: Dict[str, Any]):
    """Assemble a CTIS searchCriteria dict from filtered-search arguments.

    Returns ``(criteria, None)``, or ``(None, error_message)`` if an argument
    fails validation.
    """
    criteria: Dict[str, Any] = {}
    contain_all = (arguments.get("query") or arguments.get("contain_all") or "").strip()
    if contain_all:
        criteria["containAll"] = contain_all

    for arg_name, api_key in _CTIS_SCALAR_FILTERS.items():
        val = arguments.get(arg_name)
        if val is None:
            continue
        if isinstance(val, str) and not val.strip():
            continue
        criteria[api_key] = val

    for arg_name, api_key in _CTIS_LIST_FILTERS.items():
        items = _coerce_list(arguments.get(arg_name))
        if not items:
            continue
        # Every value CTIS acts on is validated first: CTIS ignores a value it
        # does not recognise on gender, trialRegion and therapeuticAreaCode,
        # and answers an unknown msc with zero trials, so an unchecked typo
        # becomes a confident wrong count either way.
        if api_key == "status":
            values, error = _validate_status(items)
        elif api_key == "gender":
            values, error = _validate_codes(
                items, _CTIS_GENDER_CODES, "gender", arg_name
            )
        elif api_key == "ageGroupCode":
            values, error = _validate_codes(
                items,
                _CTIS_AGE_GROUP_CODES,
                "age group",
                arg_name,
                consequence=(
                    "CTIS answers an unknown age group code with zero trials rather "
                    "than an error, which reads as 'there are no such trials'."
                ),
            )
        elif api_key == "trialRegion":
            values, error = _validate_codes(
                items, _CTIS_TRIAL_REGION_CODES, "trial region", arg_name
            )
        elif api_key == "therapeuticAreaCode":
            values, error = _validate_therapeutic_area(items)
        elif api_key == "msc":
            values, error = _validate_msc(items, arg_name)
        else:
            values, error = [str(it) for it in items], None
        if error:
            return None, error
        criteria.setdefault(api_key, [])
        for value in values:
            if value not in criteria[api_key]:
                criteria[api_key].append(value)
    return criteria, None


@register_tool("CTISSearchTrialsTool")
class CTISSearchTrialsTool(BaseTool):
    """Search EU CTIS clinical trials by free text or structured filters.

    Behavior is selected by the tool's configured ``name``: the
    ``CTIS_search_trials_filtered`` entry assembles a structured
    ``searchCriteria`` body from filter arguments (status, medical condition,
    phase, age group, gender, has-results, sponsor, country/MSC, etc.), while
    every other entry performs the original ``containAll`` free-text search.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("fields", {}).get("timeout", 30)
        self._tool_name = (tool_config.get("name") or "").strip()

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if self._tool_name == "CTIS_search_trials_filtered":
            return self._run_filtered(arguments)
        return self._run_freetext(arguments)

    def _run_filtered(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        criteria, error = _build_search_criteria(arguments)
        if error:
            return {"status": "error", "error": error}
        if not criteria:
            return {
                "status": "error",
                "error": (
                    "At least one search filter is required (e.g. "
                    "medical_condition, query/contain_all, status, "
                    "trial_phase_code, age_group_code, sponsor)."
                ),
            }
        meta: Dict[str, Any] = {"search_criteria": criteria}
        resolved = {}
        if criteria.get("msc"):
            resolved["msc"] = [
                f"{code}={_MSC_NAMES.get(code, 'unknown')}" for code in criteria["msc"]
            ]
        if criteria.get("gender"):
            resolved["gender"] = [
                f"{code}={_CTIS_GENDER_CODES.get(code)}" for code in criteria["gender"]
            ]
        if criteria.get("trialRegion"):
            resolved["trial_region"] = [
                f"{code}={_CTIS_TRIAL_REGION_CODES.get(code)}"
                for code in criteria["trialRegion"]
            ]
        if criteria.get("ageGroupCode"):
            resolved["age_group"] = [
                f"{code}={_CTIS_AGE_GROUP_CODES.get(code)}"
                for code in criteria["ageGroupCode"]
            ]
        if criteria.get("therapeuticAreaCode"):
            resolved["therapeutic_area"] = [
                f"{code}={_THERAPEUTIC_AREA_BY_CODE.get(code)}"
                for code in criteria["therapeuticAreaCode"]
            ]
        if resolved:
            meta["filters_resolved"] = resolved
        return self._search(arguments, criteria, meta)

    def _run_freetext(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = (arguments.get("query") or "").strip()
        if not query:
            return {
                "status": "error",
                "error": "'query' is required (e.g. 'breast cancer')",
            }
        return self._search(arguments, {"containAll": query}, {"query": query})

    def _search(
        self,
        arguments: Dict[str, Any],
        criteria: Dict[str, Any],
        extra_meta: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Run a CTIS search with the given criteria and format the results."""
        pagination, pagination_error = _pagination(arguments)
        if pagination_error:
            return {"status": "error", "error": pagination_error}
        body = {
            "pagination": pagination,
            "searchCriteria": criteria,
        }
        result = self._post_search(body)
        if isinstance(result, dict) and result.get("status") == "error":
            return result
        return self._format_results(result, extra_meta, pagination)

    def _post_search(self, body: Dict[str, Any]) -> Any:
        """POST to the CTIS search endpoint. Returns parsed JSON or an error dict."""
        try:
            resp = requests.post(
                f"{CTIS_BASE}/search", json=body, headers=_HEADERS, timeout=self.timeout
            )
            resp.raise_for_status()
            payload = resp.json()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"CTIS request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"CTIS request failed: {e}"}
        except ValueError:
            return {"status": "error", "error": "CTIS returned a non-JSON response"}
        return payload

    @staticmethod
    def _format_results(
        payload: Any,
        extra_meta: Dict[str, Any],
        requested_pagination: Dict[str, int],
    ) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            return {"status": "error", "error": "CTIS response was not a JSON object"}
        items = payload.get("data")
        pag = payload.get("pagination")
        if not isinstance(items, list) or not isinstance(pag, dict):
            return {
                "status": "error",
                "error": "CTIS response did not contain data and pagination objects",
            }
        requested_page = requested_pagination["page"]
        requested_limit = requested_pagination["size"]
        current_page = pag.get("currentPage")
        if isinstance(current_page, int) and current_page != requested_page:
            return {
                "status": "error",
                "error": (
                    f"CTIS ignored requested page {requested_page} and returned "
                    f"page {current_page}"
                ),
            }
        trials = [
            {
                "ct_number": it.get("ctNumber"),
                "title": it.get("ctTitle") or it.get("shortTitle"),
                "short_title": it.get("shortTitle"),
                "status": it.get("ctStatus"),
                "conditions": it.get("conditions"),
                "products": it.get("product"),
                "therapeutic_areas": it.get("therapeuticAreas"),
                "phase": it.get("trialPhase"),
                "sponsor": it.get("sponsor"),
                "sponsor_type": it.get("sponsorType"),
                "countries": it.get("trialCountries"),
                "age_group": it.get("ageGroup"),
                "age_range_secondary": it.get("ageRangeSecondary"),
                "gender": it.get("gender"),
                "trial_region": it.get("trialRegion"),
                "total_enrolled": it.get("totalNumberEnrolled"),
                "primary_endpoint": it.get("primaryEndPoint"),
                "endpoints": it.get("endPoint"),
                "results_first_received": it.get("resultsFirstReceived"),
                "start_date_eu": it.get("startDateEU"),
                "decision_date": it.get("decisionDate"),
                "decision_date_overall": it.get("decisionDateOverall"),
                "last_publication_update": it.get("lastPublicationUpdate"),
                "last_updated": it.get("lastUpdated"),
            }
            for it in items
            if isinstance(it, dict)
        ]
        total_records = pag.get("totalRecords")
        total_pages = pag.get("totalPages")
        returned = len(trials)
        upstream_next = pag.get("nextPage")
        upstream_previous = pag.get("prevPage")
        if isinstance(upstream_next, bool):
            has_more = upstream_next
        elif isinstance(current_page, int) and isinstance(total_pages, int):
            has_more = current_page < total_pages
        elif isinstance(total_records, int):
            has_more = (requested_page - 1) * requested_limit + returned < total_records
        else:
            has_more = returned == requested_limit
        stalled = bool(has_more and returned == 0)
        metadata = {
            "total_records": total_records if isinstance(total_records, int) else None,
            "total_records_is_exact": isinstance(total_records, int),
            "page": current_page if isinstance(current_page, int) else requested_page,
            "requested_page": requested_page,
            "limit": requested_limit,
            "total_pages": total_pages if isinstance(total_pages, int) else None,
            "returned": returned,
            "has_more": has_more,
            "next_page": requested_page + 1 if has_more and not stalled else None,
            "previous_page": (
                requested_page - 1
                if requested_page > 1 and upstream_previous is not False
                else None
            ),
            "stalled": stalled,
            "result_set_complete": bool(
                requested_page == 1
                and isinstance(total_records, int)
                and returned == total_records
            ),
            "upstream_warning": payload.get("showWarning"),
            "source": "EU CTIS",
        }
        metadata.update(extra_meta)
        return {"status": "success", "data": trials, "metadata": metadata}


@register_tool("CTISGetTrialTool")
class CTISGetTrialTool(BaseTool):
    """Retrieve a single EU CTIS trial by CT number."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("fields", {}).get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        ct_number = (arguments.get("ct_number") or "").strip()
        if not ct_number:
            return {
                "status": "error",
                "error": "'ct_number' is required (e.g. '2022-503001-38-01')",
            }

        try:
            resp = requests.get(
                f"{CTIS_BASE}/retrieve/{ct_number}",
                headers=_HEADERS,
                timeout=self.timeout,
            )
            if resp.status_code == 404:
                return {
                    "status": "success",
                    "data": {},
                    "metadata": {
                        "query_ct_number": ct_number,
                        "note": f"No CTIS trial found for '{ct_number}'.",
                    },
                }
            resp.raise_for_status()
            rec = resp.json()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"CTIS request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"CTIS request failed: {e}"}
        except ValueError:
            return {"status": "error", "error": "CTIS returned a non-JSON response"}

        if not isinstance(rec, dict) or not rec:
            return {
                "status": "success",
                "data": {},
                "metadata": {"query_ct_number": ct_number},
            }
        return {
            "status": "success",
            "data": {
                "ct_number": rec.get("ctNumber"),
                "status_code": rec.get("ctPublicStatusCode"),
                "status": rec.get("ctStatus"),
                "start_date_eu": rec.get("startDateEU"),
                "decision_date": rec.get("decisionDate"),
                "publish_date": rec.get("publishDate"),
                "trial_region": rec.get("trialRegion"),
                "trial_region_code": rec.get("trialRegionCode"),
                "authorized_application": rec.get("authorizedApplication"),
                "events": rec.get("events"),
                "results": rec.get("results"),
                "documents": rec.get("documents"),
                "corrective_measures": rec.get("correctiveMeasures"),
            },
            "metadata": {"query_ct_number": ct_number, "source": "EU CTIS"},
        }
