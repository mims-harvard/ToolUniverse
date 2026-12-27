"""
Cancer Prognosis Tool - cBioPortal-based survival and expression data retrieval.

Provides direct access to cancer genomics survival data through the cBioPortal
public REST API (www.cbioportal.org/api). Complements existing TIMER tools by
offering raw survival data retrieval and gene expression queries.

Operations:
  - get_survival_data    : Retrieve OS/DFS clinical survival data for a study
  - get_gene_expression  : Fetch gene expression across samples in a study
  - search_studies       : Search cBioPortal studies by keyword/cancer type
  - get_study_summary    : Get summary statistics for a cancer study
"""

import time
import requests
from typing import Dict, Any, List, Optional, Tuple
from .base_tool import BaseTool
from .tool_registry import register_tool

CBIOPORTAL_BASE = "https://www.cbioportal.org/api"

# A study description is a paragraph with HTML links in it. The cut stays,
# because a search answers up to 100 of them, but it is disclosed per row
# rather than applied in silence at 200 characters.
DESCRIPTION_CHARACTERS = 1000

# Map TCGA abbreviations to cBioPortal study IDs (Firehose Legacy)
TCGA_STUDY_MAP = {
    "ACC": "acc_tcga",
    "BLCA": "blca_tcga",
    "BRCA": "brca_tcga",
    "CESC": "cesc_tcga",
    "CHOL": "chol_tcga",
    "COAD": "coadread_tcga",
    "COADREAD": "coadread_tcga",  # Feature-38B-04: combined colon+rectal TCGA cohort alias
    "DLBC": "dlbc_tcga",
    "ESCA": "esca_tcga",
    "GBM": "gbm_tcga",
    "HNSC": "hnsc_tcga",
    "KICH": "kich_tcga",
    "KIRC": "kirc_tcga",
    "KIRP": "kirp_tcga",
    "LAML": "laml_tcga",
    "LGG": "lgg_tcga",
    "LIHC": "lihc_tcga",
    "LUAD": "luad_tcga",
    "LUSC": "lusc_tcga",
    "MESO": "meso_tcga",
    "OV": "ov_tcga",
    "PAAD": "paad_tcga",
    "PCPG": "pcpg_tcga",
    "PRAD": "prad_tcga",
    "READ": "coadread_tcga",
    "SARC": "sarc_tcga",
    "SKCM": "skcm_tcga",
    "STAD": "stad_tcga",
    "TGCT": "tgct_tcga",
    "THCA": "thca_tcga",
    "THYM": "thym_tcga",
    "UCEC": "ucec_tcga",
    "UCS": "ucs_tcga",
    "UVM": "uvm_tcga",
}

# Feature-53A-014: common cancer name aliases → TCGA abbreviation.
# Users often pass natural-language names like 'breast', 'colon', 'lung' instead of
# TCGA codes like 'BRCA', 'COAD', 'LUAD'. Map these to the most common TCGA study.
_CANCER_NAME_ALIASES: Dict[str, str] = {
    "BREAST": "BRCA",
    "BREAST CANCER": "BRCA",
    "COLON": "COAD",
    "COLORECTAL": "COADREAD",
    "COLON CANCER": "COAD",
    "COLORECTAL CANCER": "COADREAD",
    "RECTAL": "READ",
    "LUNG": "LUAD",
    "LUNG CANCER": "LUAD",
    "LUNG ADENOCARCINOMA": "LUAD",
    "LUAD": "LUAD",
    "NSCLC": "LUAD",
    "LUNG SQUAMOUS": "LUSC",
    "LUNG SQUAMOUS CELL": "LUSC",
    "LUSC": "LUSC",
    "GLIOBLASTOMA": "GBM",
    "GBM": "GBM",
    "OVARIAN": "OV",
    "OVARY": "OV",
    "OVARIAN CANCER": "OV",
    "PROSTATE": "PRAD",
    "PROSTATE CANCER": "PRAD",
    "PANCREATIC": "PAAD",
    "PANCREAS": "PAAD",
    "PANCREATIC CANCER": "PAAD",
    "PANCREATIC DUCTAL ADENOCARCINOMA": "PAAD",
    "PDAC": "PAAD",
    "BLADDER": "BLCA",
    "BLADDER CANCER": "BLCA",
    "UROTHELIAL": "BLCA",
    "MELANOMA": "SKCM",
    "SKIN MELANOMA": "SKCM",
    "KIDNEY": "KIRC",
    "RENAL CELL CARCINOMA": "KIRC",
    "RCC": "KIRC",
    "LIVER": "LIHC",
    "HEPATOCELLULAR": "LIHC",
    "HCC": "LIHC",
    "STOMACH": "STAD",
    "GASTRIC": "STAD",
    "GASTRIC CANCER": "STAD",
    "ENDOMETRIAL": "UCEC",
    "UTERINE": "UCEC",
    "ENDOMETRIAL CANCER": "UCEC",
    "THYROID": "THCA",
    "THYROID CANCER": "THCA",
    "CERVICAL": "CESC",
    "CERVICAL CANCER": "CESC",
    "HEAD AND NECK": "HNSC",
    "HNSC": "HNSC",
    "GLIOMA": "LGG",
    "LOW GRADE GLIOMA": "LGG",
    "ACUTE MYELOID LEUKEMIA": "LAML",
    "AML": "LAML",
    "SARCOMA": "SARC",
    "TESTICULAR": "TGCT",
    # Feature-57A-004: lymphoma aliases — DLBCL is the most common TCGA lymphoma study
    "DLBCL": "DLBC",
    "DLBC": "DLBC",
    "DIFFUSE LARGE B-CELL LYMPHOMA": "DLBC",
    "DIFFUSE LARGE B CELL LYMPHOMA": "DLBC",
    "LARGE CELL LYMPHOMA": "DLBC",
    "LYMPHOMA": "DLBC",
    "B-CELL LYMPHOMA": "DLBC",
    "B CELL LYMPHOMA": "DLBC",
}

# Names that are wider than the cohort they lead to, or that share a cohort.
_COHORT_NOTES: Dict[str, str] = {
    "luad_tcga": (
        "This cohort holds lung adenocarcinoma only. Squamous cell carcinoma is in "
        "'LUSC'; small-cell lung cancer is not in TCGA."
    ),
    "kirc_tcga": (
        "This cohort holds clear-cell carcinoma only. Papillary is in 'KIRP', "
        "chromophobe in 'KICH'."
    ),
    "coadread_tcga": (
        "This cohort holds colon and rectal tumours together; filter by site "
        "before calling a result colon-only or rectum-only."
    ),
    "lgg_tcga": (
        "This cohort holds lower-grade glioma only. Glioblastoma is in 'GBM'."
    ),
    "dlbc_tcga": (
        "This cohort holds diffuse large B-cell lymphoma only (48 cases); TCGA has "
        "no other lymphoma."
    ),
    "skcm_tcga": "This cohort holds cutaneous melanoma, mostly metastases.",
}
_WIDER_NAMES = {
    "LUNG",
    "LUNG CANCER",
    "NSCLC",
    "KIDNEY",
    "RENAL CELL CARCINOMA",
    "RCC",
    "COAD",
    "COLON",
    "COLON CANCER",
    "READ",
    "RECTAL",
    "GLIOMA",
    "LYMPHOMA",
    "B-CELL LYMPHOMA",
    "B CELL LYMPHOMA",
    "LARGE CELL LYMPHOMA",
    "MELANOMA",
}


def _cohort_note(asked: Any, study_id: str) -> Optional[str]:
    """What the cohort leaves out, when the name asked for says more."""
    if str(asked).strip().upper() in _WIDER_NAMES:
        return _COHORT_NOTES.get(study_id)
    return None


class _CBioPortalError(Exception):
    """cBioPortal gave no answer; this is not 'no such study'."""


def _number(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _no_answer(reason: str) -> str:
    return (
        "cBioPortal did not answer after 3 attempts ({}). This says nothing about "
        "whether the study, gene or data exist; try again later."
    ).format(reason)


@register_tool("CancerPrognosisTool")
class CancerPrognosisTool(BaseTool):
    """
    Cancer prognosis data retrieval from cBioPortal.

    Queries the cBioPortal REST API for survival clinical data,
    gene expression values, and study information. Provides raw data
    that can be used with local Survival Analysis tools for custom
    Kaplan-Meier, log-rank, and Cox regression analyses.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        # Infer operation from tool config enum (each CancerPrognosis tool has
        # a single fixed const value in the schema, e.g., "get_survival_data")
        if not operation:
            schema_op = (
                self.parameter.get("properties", {})
                .get("operation", {})
                .get("enum", [None])[0]
            )
            if schema_op:
                operation = schema_op
            else:
                return {
                    "status": "error",
                    "error": "Missing required parameter: operation. Use one of: get_survival_data, get_gene_expression, search_studies, get_study_summary",
                }

        operation_handlers = {
            "get_survival_data": self._get_survival_data,
            "get_gene_expression": self._get_gene_expression,
            "search_studies": self._search_studies,
            "get_study_summary": self._get_study_summary,
        }

        handler = operation_handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": "Unknown operation: {}".format(operation),
                "available_operations": list(operation_handlers.keys()),
            }

        try:
            return handler(arguments)
        except _CBioPortalError as e:
            return {"status": "error", "error": str(e)}
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "cBioPortal API request timed out"}
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to cBioPortal API"}
        except Exception as e:
            return {"status": "error", "error": "Operation failed: {}".format(str(e))}

    # -- helpers -----------------------------------------------------------------

    def _resolve_study(self, cancer_or_study):
        # type: (str) -> str
        """Resolve TCGA abbreviation or study ID to a cBioPortal study ID."""
        upper = cancer_or_study.upper()
        if upper in TCGA_STUDY_MAP:
            return TCGA_STUDY_MAP[upper]
        # Feature-53A-014: try common cancer name aliases (e.g., 'breast' → 'BRCA' → 'brca_tcga')
        tcga_code = _CANCER_NAME_ALIASES.get(upper)
        if tcga_code and tcga_code in TCGA_STUDY_MAP:
            return TCGA_STUDY_MAP[tcga_code]
        # Already a full cBioPortal study ID (e.g., 'brca_mapk_hp_msk_2021')
        return cancer_or_study

    def _api_get(self, path, params=None, timeout=30):
        # type: (str, Optional[Dict], int) -> Optional[Any]
        """GET request to cBioPortal API with retry; None means it has no record."""
        url = "{}{}".format(CBIOPORTAL_BASE, path)
        reason = ""
        for attempt in range(3):
            try:
                r = self.session.get(url, params=params, timeout=timeout)
                if r.status_code == 200:
                    return r.json()
                if r.status_code == 404:
                    return None
                reason = "HTTP {}".format(r.status_code)
            except requests.exceptions.RequestException as e:
                reason = str(e) or type(e).__name__
            if attempt < 2:
                time.sleep(2**attempt)
        raise _CBioPortalError(_no_answer(reason))

    def _api_post(self, path, json_data, params=None, timeout=60):
        # type: (str, Any, Optional[Dict], int) -> Optional[Any]
        """POST request to cBioPortal API with retry; None means it has no record."""
        url = "{}{}".format(CBIOPORTAL_BASE, path)
        reason = ""
        for attempt in range(3):
            try:
                r = self.session.post(
                    url, json=json_data, params=params, timeout=timeout
                )
                if r.status_code == 200:
                    return r.json()
                if r.status_code == 404:
                    return None
                reason = "HTTP {}".format(r.status_code)
            except requests.exceptions.RequestException as e:
                reason = str(e) or type(e).__name__
            if attempt < 2:
                time.sleep(2**attempt)
        raise _CBioPortalError(_no_answer(reason))

    def _api_get_all_pages(self, path, params=None, page_size=10000, timeout=60):
        # type: (str, Optional[Dict], int, int) -> Optional[Tuple[List[Any], int]]
        """Fetch every page from a cBioPortal list endpoint."""
        records = []  # type: List[Any]
        page_number = 0
        while True:
            page_params = dict(params or {})
            page_params.update({"pageSize": page_size, "pageNumber": page_number})
            page = self._api_get(path, params=page_params, timeout=timeout)
            if page is None:
                return None
            records.extend(page)
            page_number += 1
            if len(page) < page_size:
                break
        return records, page_number

    def _get_expression_units(self, profile_id, profile_name=None):
        # type: (str, Optional[str]) -> str
        """Feature-49A-M1: Infer expression data type/units from the cBioPortal profile.
        Feature-54A-002: Prefer the actual profile name from the API (e.g., 'mRNA expression
        (log2 RNA Seq RPKM)') over ID-based inference, since some studies use misleading
        ID suffixes (e.g., aml_ohsu_2022 uses _rna_seq_v2_mrna but stores log2 RPKM).
        """
        if profile_name:
            return profile_name
        pid = profile_id.lower()
        if "rna_seq_v2_mrna" in pid:
            return "RSEM (RNA Seq V2 normalized expected read counts)"
        if "rna_seq_mrna" in pid:
            return "RPKM (RNA-seq reads per kilobase per million)"
        if "mrna_median_all_sample" in pid or "mrna_median" in pid:
            return "median mRNA expression (microarray or RNA-seq)"
        if "_zscores" in pid:
            return "z-scores (relative expression normalized within study)"
        if "mrna" in pid:
            return "mRNA expression"
        return "expression values"

    def _get_mrna_profile(self, study_id):
        # type: (str) -> Optional[Tuple[str, str]]
        """Find the best mRNA expression profile for a study.
        Returns (profile_id, profile_name) tuple, or None if not found.
        Feature-54A-002: also return the human-readable profile name so _get_expression_units
        can use the actual description instead of inferring from the profile ID string.
        """
        profiles = self._api_get(
            "/studies/{}/molecular-profiles".format(study_id),
            params={"projection": "SUMMARY"},
        )
        if not profiles:
            return None
        preferred = ["_rna_seq_v2_mrna", "_rna_seq_mrna", "_mrna"]
        for suffix in preferred:
            for p in profiles:
                pid = p.get("molecularProfileId", "")
                if (
                    p.get("molecularAlterationType") == "MRNA_EXPRESSION"
                    and pid.endswith(suffix)
                    and not pid.endswith("_Zscores")
                ):
                    # The profile record states its own datatype -- Z-SCORE,
                    # CONTINUOUS, DISCRETE -- and the alteration type. The
                    # units were being inferred from substrings of the
                    # profile id, which the code's own comment says is
                    # unreliable; the response says it outright.
                    return (
                        pid,
                        p.get("name", ""),
                        p.get("datatype"),
                        p.get("molecularAlterationType"),
                        p.get("description"),
                    )
        # Newer studies name the profile by its unit, e.g. *_mrna_seq_tpm.
        # cBioPortal files miRNA under the same type; it holds no genes.
        for p in profiles:
            if (
                p.get("molecularAlterationType") == "MRNA_EXPRESSION"
                and p.get("datatype") == "CONTINUOUS"
                and "_mirna" not in p.get("molecularProfileId", "").lower()
            ):
                return (
                    p.get("molecularProfileId", ""),
                    p.get("name", ""),
                    p.get("datatype"),
                    p.get("molecularAlterationType"),
                    p.get("description"),
                )
        return None

    def _get_gene_entrez_id(self, symbol):
        # type: (str) -> Optional[int]
        """Resolve gene symbol to Entrez ID."""
        data = self._api_get(
            "/genes/{}".format(symbol.upper()),
            params={"projection": "SUMMARY"},
            timeout=10,
        )
        if data:
            return data.get("entrezGeneId")
        return None

    # -- operations --------------------------------------------------------------

    def _get_survival_data(self, arguments):
        # type: (Dict[str, Any]) -> Dict[str, Any]
        """Retrieve OS and DFS survival clinical data for a study."""
        # Feature-62B-001: warn on unrecognized parameters that will be silently ignored.
        # CancerPrognosis_get_survival_data only supports cancer/cancer_type/study_id and limits.
        # Gene and subtype filtering is not supported — explicitly warn the user.
        _known_survival_params = {
            "cancer",
            "cancer_type",
            "study_id",
            "limit",
            "max_patients",
            "patient_offset",
            "endpoint",
            "operation",
        }
        _unknown_survival = [k for k in arguments if k not in _known_survival_params]
        if _unknown_survival:
            return {
                "status": "error",
                "error": (
                    f"Unrecognized parameter(s) for get_survival_data: {', '.join(_unknown_survival)}. "
                    "Supported parameters: cancer (TCGA abbreviation or cBioPortal study ID), "
                    "cancer_type (alias), study_id (alias), max_patients (output limit). "
                    "Note: gene-stratified survival (high vs low expressors) and subtype filtering "
                    "are not supported by this tool — use CancerPrognosis_get_gene_expression "
                    "to get expression values per sample, then stratify externally."
                ),
            }

        cancer = (
            arguments.get("cancer")
            or arguments.get("cancer_type")
            or arguments.get("study_id")  # Feature-40A-05: study_id alias
        )
        if not cancer:
            return {
                "status": "error",
                "error": "cancer is required (TCGA abbreviation like 'BRCA' or cBioPortal study ID). "
                "Also accepted: cancer_type, study_id.",
            }

        study_id = self._resolve_study(cancer)
        # Feature-61A-002: `limit` used to be passed directly as the cBioPortal API pageSize,
        # causing severely truncated results when users passed limit=10 expecting max 10
        # patients returned (not 10 raw clinical records fetched). Now: pageSize is always
        # 10000 (enough to cover any study); `limit` is treated as alias for `max_patients`
        # (output-level control), consistent with how other tools use `limit`.
        _page_size = 10000  # internal fetch size — not user-configurable
        if arguments.get("limit") is not None:
            # Redirect user-facing limit to max_patients output control
            if "max_patients" not in arguments:
                arguments = dict(arguments)
                arguments["max_patients"] = arguments["limit"]

        page_result = self._api_get_all_pages(
            "/studies/{}/clinical-data".format(study_id),
            params={
                "clinicalDataType": "PATIENT",
                "projection": "SUMMARY",
            },
            page_size=_page_size,
            timeout=60,
        )
        if page_result is None:
            tcga_types = sorted(TCGA_STUDY_MAP.keys())
            return {
                "status": "error",
                "error": (
                    "Study '{}' not found or no clinical data available (resolved to study_id='{}')."
                    " If this is a TCGA cancer type, use one of the 33 supported codes: {}."
                    " For non-TCGA cancers, use CancerPrognosis_search_studies(keyword='{}') to find"
                    " available studies and confirm they include survival data."
                ).format(cancer, study_id, ", ".join(tcga_types), cancer.lower()),
            }
        data, clinical_pages_fetched = page_result

        # Extract survival-related fields
        os_months = {}  # type: Dict[str, float]
        os_status = {}  # type: Dict[str, str]
        dfs_months = {}  # type: Dict[str, float]
        dfs_status = {}  # type: Dict[str, str]
        patient_ages = {}  # type: Dict[str, str]
        by_attribute = {}  # type: Dict[str, Dict[str, str]]
        for rec in data:
            by_attribute.setdefault(rec.get("clinicalAttributeId") or "", {})[
                rec.get("patientId", "")
            ] = rec.get("value", "")
        endpoints = {
            name[: -len("_MONTHS")]: sum(
                1
                for pid, value in months.items()
                if pid in by_attribute[name[: -len("_MONTHS")] + "_STATUS"]
                and _number(value) is not None
            )
            for name, months in by_attribute.items()
            if name.endswith("_MONTHS")
            and name[: -len("_MONTHS")] + "_STATUS" in by_attribute
        }

        survival_attrs = {"OS_MONTHS", "OS_STATUS", "DFS_MONTHS", "DFS_STATUS", "AGE"}
        for rec in data:
            attr = rec.get("clinicalAttributeId")
            if attr not in survival_attrs:
                continue
            pid = rec.get("patientId", "")
            val = rec.get("value", "")
            if attr == "OS_MONTHS":
                try:
                    os_months[pid] = float(val)
                except (ValueError, TypeError):
                    pass
            elif attr == "OS_STATUS":
                os_status[pid] = val
            elif attr == "DFS_MONTHS":
                try:
                    dfs_months[pid] = float(val)
                except (ValueError, TypeError):
                    pass
            elif attr == "DFS_STATUS":
                dfs_status[pid] = val
            elif attr == "AGE":
                patient_ages[pid] = val

        # Build patient-level survival records
        all_patients = sorted(set(os_months.keys()) | set(dfs_months.keys()))
        os_patients = sorted(set(os_months.keys()) & set(os_status.keys()))
        dfs_patients = sorted(set(dfs_months.keys()) & set(dfs_status.keys()))

        # Create OS patient-level list (up to 500 for reasonable response size)
        max_patients = min(max(int(arguments.get("max_patients", 500)), 1), 2000)
        patient_offset = max(int(arguments.get("patient_offset", 0)), 0)
        os_page = os_patients[patient_offset : patient_offset + max_patients]
        os_records = []
        for pid in os_page:
            rec = {
                "patient_id": pid,
                "os_months": os_months[pid],
                "os_status": os_status[pid],
                "event": 1
                if (
                    "DECEASED" in os_status[pid].upper()
                    or os_status[pid].startswith("1:")
                )
                else 0,
            }
            if pid in patient_ages:
                rec["age"] = patient_ages[pid]
            os_records.append(rec)

        # Create DFS patient-level list
        dfs_page = dfs_patients[patient_offset : patient_offset + max_patients]
        dfs_records = []
        for pid in dfs_page:
            rec = {
                "patient_id": pid,
                "dfs_months": dfs_months[pid],
                "dfs_status": dfs_status[pid],
                "event": 1
                if "Recurred" in dfs_status[pid] or dfs_status[pid].startswith("1:")
                else 0,
            }
            dfs_records.append(rec)

        # Feature-60A-005: detect when study uses non-standard survival attribute names.
        # Consortium studies (CPTAC, ICGC, etc.) often store survival data under
        # different field names — the tool silently returns 0 patients in that case.
        nonstandard_warning = ""
        if len(all_patients) == 0 and data:
            present_attrs = {rec.get("clinicalAttributeId", "") for rec in data}
            _survival_indicators = {
                "VITAL_STATUS",
                "OVERALL_SURVIVAL",
                "SURVIVAL_STATUS",
                "PATH_DIAG_TO_DEATH_DAYS",
                "PATH_DIAG_TO_LAST_CONTACT_DAYS",
                "DAYS_TO_DEATH",
                "DAYS_TO_LAST_FOLLOWUP",
                "DAYS_TO_LAST_CONTACT",
            }
            found = sorted(_survival_indicators & present_attrs)
            if found:
                nonstandard_warning = (
                    " WARNING: This study has {} clinical records but no standard"
                    " OS_MONTHS/OS_STATUS fields. It uses non-standard survival"
                    " attributes ({}) that this tool does not currently support."
                    " Use CancerPrognosis_search_studies to verify study content,"
                    " or query the cBioPortal API directly for this study."
                ).format(len(data), ", ".join(found))

        os_has_more = patient_offset + len(os_records) < len(os_patients)
        dfs_has_more = patient_offset + len(dfs_records) < len(dfs_patients)
        result = {
            "status": "success",
            "data": {
                "study_id": study_id,
                "cancer": cancer.upper()
                if cancer.upper() in TCGA_STUDY_MAP
                else cancer,
                "total_patients": len(all_patients),
                "clinical_records_fetched": len(data),
                "clinical_pages_fetched": clinical_pages_fetched,
                "patient_offset": patient_offset,
                "overall_survival": {
                    "total_patients_with_os_data": len(os_patients),
                    "n_patients": len(os_records),
                    "n_events": sum(1 for r in os_records if r["event"] == 1),
                    "patients": os_records,
                    "has_more": os_has_more,
                    "next_patient_offset": patient_offset + len(os_records)
                    if os_has_more
                    else None,
                },
                "disease_free_survival": {
                    "total_patients_with_dfs_data": len(dfs_patients),
                    "n_patients": len(dfs_records),
                    "n_events": sum(1 for r in dfs_records if r["event"] == 1),
                    "patients": dfs_records,
                    "has_more": dfs_has_more,
                    "next_patient_offset": patient_offset + len(dfs_records)
                    if dfs_has_more
                    else None,
                },
                "note": "Use Survival_kaplan_meier or Survival_log_rank_test tools for analysis of this data."
                + nonstandard_warning,
            },
        }

        result["data"]["patients_by_endpoint"] = dict(sorted(endpoints.items()))
        note = _cohort_note(cancer, study_id)
        if note:
            result["data"]["cohort_note"] = note
        # PFS and the others are sent when asked for, or when the study has
        # neither OS nor DFS: 0 patients would read as "no survival data".
        wanted = arguments.get("endpoint")
        if wanted:
            chosen = [str(wanted).strip().upper()]
            if chosen[0] not in endpoints:
                return {
                    "status": "error",
                    "error": "Study '{}' has no {} data. It has: {}.".format(
                        study_id, chosen[0], ", ".join(sorted(endpoints)) or "none"
                    ),
                }
        elif not os_patients and not dfs_patients:
            chosen = sorted(endpoints)
        else:
            chosen = []
        chosen = [e for e in chosen if e not in ("OS", "DFS")]
        if chosen:
            other = {}
            for endpoint in chosen:
                months = by_attribute[endpoint + "_MONTHS"]
                status = by_attribute[endpoint + "_STATUS"]
                rows = [
                    {
                        "patient_id": pid,
                        "months": _number(months[pid]),
                        "status": status[pid],
                        "event": 1 if status[pid].startswith("1:") else 0,
                    }
                    for pid in sorted(months)
                    if pid in status and _number(months[pid]) is not None
                ]
                page = rows[patient_offset : patient_offset + max_patients]
                end = patient_offset + len(page)
                other[endpoint] = {
                    "total_patients": len(rows),
                    "n_patients": len(page),
                    "n_events": sum(r["event"] for r in page),
                    "patients": page,
                    "has_more": end < len(rows),
                    "next_patient_offset": end if end < len(rows) else None,
                }
            result["data"]["other_endpoints"] = other

        return result

    def _get_gene_expression(self, arguments):
        # type: (Dict[str, Any]) -> Dict[str, Any]
        """Fetch gene expression values across samples in a study."""
        # Feature-53A-013: give explicit study_id priority when it looks like a full cBioPortal
        # study ID (contains underscores and is not a TCGA abbreviation). Previously,
        # 'cancer' or 'cancer_type' could silently override study_id because they appear
        # first in the or-chain — e.g., cancer='brca' + study_id='brca_mapk_hp_msk_2021'
        # would resolve to 'brca_tcga' instead of the specified study.
        study_id_arg = arguments.get("study_id")
        cancer_arg = arguments.get("cancer") or arguments.get("cancer_type")
        if (
            study_id_arg
            and "_" in str(study_id_arg)
            and str(study_id_arg).upper() not in TCGA_STUDY_MAP
            and str(study_id_arg).upper() not in _CANCER_NAME_ALIASES
        ):
            # Explicit full cBioPortal study ID (e.g., 'brca_mapk_hp_msk_2021') — use directly
            cancer = study_id_arg
        else:
            cancer = cancer_arg or study_id_arg  # Feature-40A-05
        gene = (
            arguments.get("gene")
            or arguments.get("gene_symbol")  # Feature-47A-03
            or arguments.get("gene_name")
        )

        if not cancer:
            return {
                "status": "error",
                "error": "cancer is required (e.g., 'BRCA', 'LUAD')",
            }
        if not gene:
            return {
                "status": "error",
                "error": "gene is required (e.g., 'TP53', 'BRCA1')",
            }

        # Feature-53A-013: explicit study_id tracking for study_note message (Feature-54A-004)
        study_was_explicit = (
            cancer == study_id_arg and study_id_arg and "_" in str(study_id_arg)
        )
        study_id = self._resolve_study(cancer)
        # _get_mrna_profile returns (profile_id, name, datatype, type, description)
        profile_result = self._get_mrna_profile(study_id)
        if not profile_result:
            # Feature-58B-007: distinguish "not a TCGA type" from "study exists but no expression data".
            # Provide actionable guidance rather than a terse error.
            tcga_types = sorted(TCGA_STUDY_MAP.keys())
            return {
                "status": "error",
                "error": (
                    "No mRNA expression profile found for '{}' (resolved to study_id='{}')."
                    " If this is a TCGA cancer type, use one of the 33 supported codes: {}."
                    " For non-TCGA cancers, use CancerPrognosis_search_studies(keyword='{}') to find"
                    " available studies and confirm they include an mRNA expression profile."
                ).format(cancer, study_id, ", ".join(tcga_types), cancer.lower()),
            }
        (
            profile_id,
            profile_name,
            profile_datatype,
            profile_type,
            profile_description,
        ) = profile_result

        entrez_id = self._get_gene_entrez_id(gene)
        if not entrez_id:
            return {
                "status": "error",
                "error": "Gene '{}' not found in cBioPortal".format(gene),
            }

        # Get samples
        # Feature-44A-02: max_samples is the desired *output* count, not the fetch limit.
        # Every sample of the study is read, whatever max_samples is: the summary
        # and the count describe the cohort (500 of TCGA-BRCA's 1108 samples were
        # read before, so both changed with max_samples).
        # Feature-61A-003: accept max_patients as alias for max_samples (consistent with
        # get_survival_data which uses max_patients as its output-size parameter).
        max_samples = min(
            int(arguments.get("max_samples") or arguments.get("max_patients") or 500),
            2000,
        )
        samples = self._api_get(
            "/studies/{}/samples".format(study_id),
            params={"projection": "ID", "pageSize": 100000},
        )
        if not samples:
            return {
                "status": "error",
                "error": "No samples found for {}".format(cancer),
            }

        sample_ids = [s["sampleId"] for s in samples]

        # Fetch expression data
        expr_data = self._api_post(
            "/molecular-data/fetch",
            json_data={
                "entrezGeneIds": [entrez_id],
                "sampleMolecularIdentifiers": [
                    {"molecularProfileId": profile_id, "sampleId": sid}
                    for sid in sample_ids
                ],
            },
            params={"projection": "SUMMARY"},
        )
        if not expr_data:
            return {
                "status": "error",
                "error": "Expression data unavailable for {} in {}".format(
                    gene, cancer
                ),
            }

        # Extract values
        values = []
        for rec in expr_data:
            val = rec.get("value")
            if val is not None:
                values.append(
                    {
                        "sample_id": rec.get("sampleId"),
                        "patient_id": rec.get("patientId"),
                        "value": round(float(val), 4),
                    }
                )

        if not values:
            return {
                "status": "error",
                "error": "No expression values returned for {}".format(gene),
            }

        expr_values = [v["value"] for v in values]
        sorted_vals = sorted(expr_values)
        n = len(sorted_vals)
        mean_val = sum(sorted_vals) / n
        median_val = (
            sorted_vals[n // 2]
            if n % 2
            else (sorted_vals[n // 2 - 1] + sorted_vals[n // 2]) / 2
        )

        # Feature-49A-M1: derive expression units from profile_id so users know the scale
        # Feature-54A-002: pass profile_name so actual API description is used instead of inference
        expression_units = self._get_expression_units(profile_id, profile_name)

        # Feature-49A-M3: detect patients with multiple samples (primary vs. recurrent aliquots).
        # TCGA samples are suffixed -01 (primary), -02 (recurrence), etc. Joining on patient_id
        # downstream will silently double-count these patients in survival analysis.
        patient_sample_counts: Dict[str, int] = {}
        for v in values:
            pid = v.get("patient_id", "")
            if pid:
                patient_sample_counts[pid] = patient_sample_counts.get(pid, 0) + 1
        multi_sample_patients = sorted(
            p for p, c in patient_sample_counts.items() if c > 1
        )
        multi_sample_note = ""
        # Feature-50B-001: structured duplicate_aliquot_warning field (in addition to note)
        # Feature-51A-004: clarify that detection covers ALL fetched samples, not just the
        # max_samples slice returned. This prevents confusion when the user sees the warning
        # but doesn't find the affected patients in the returned sample slice.
        duplicate_aliquot_warning = None
        if multi_sample_patients:
            multi_sample_note = (
                " WARNING: {} patient(s) have multiple samples (e.g., primary + recurrence) "
                "detected across all {} fetched expression records. "
                "Joining on patient_id will double-count these patients. "
                "Affected patients: {}.".format(
                    len(multi_sample_patients),
                    len(values),
                    ", ".join(multi_sample_patients[:5])
                    + (" ..." if len(multi_sample_patients) > 5 else ""),
                )
            )
            duplicate_aliquot_warning = {
                "n_affected_patients": len(multi_sample_patients),
                "detection_scope": "all_fetched_samples",
                "n_samples_checked": len(values),
                "affected_patient_ids": multi_sample_patients[:10],
                "message": "These patients have multiple samples (e.g., primary + recurrence aliquots) "
                "detected across all fetched expression records (not just the returned slice). "
                "Joining on patient_id will double-count them in survival analysis. "
                "Deduplicate by keeping only the primary tumor sample (-01 suffix) before merging.",
            }

        # Feature-53A-015 / Feature-56A-005: truncation is now surfaced at the top-level response via
        # `truncated` and `truncation_note` fields (see bottom of function). Do not embed it
        # in the note string to avoid duplicate information in two places.

        result_data: Dict[str, Any] = {
            "study_id": study_id,
            # Feature-51A-011: disclose auto-selected study so users know which of multiple
            # available studies was used. "OV" auto-resolves to ov_tcga (Firehose Legacy),
            # but ov_tcga_pan_can_atlas_2018 or hgsoc_tcga_gdc may be preferable.
            # Feature-54A-004: don't say "Auto-selected" when user explicitly specified study_id
            "study_note": (
                "Using explicitly specified study_id='{}'.".format(study_id)
                if study_was_explicit
                else "Auto-selected study_id='{}'. Use CancerPrognosis_search_studies "
                "to find alternative cohorts for this cancer type.".format(study_id)
            ),
            "gene": gene,
            "entrez_gene_id": entrez_id,
            "profile_id": profile_id,
            "expression_units": expression_units,
            # What cBioPortal says the values ARE, beside the units inferred
            # from the profile name. A Z-SCORE and a CONTINUOUS value cannot
            # be compared and the answer did not distinguish them.
            "profile_datatype": profile_datatype,
            "profile_type": profile_type,
            "profile_description": profile_description,
            "n_samples_with_expression_data": len(values),
            "n_samples_returned": len(values[:max_samples]),
            "expression_summary": {
                "mean": round(mean_val, 4),
                "median": round(median_val, 4),
                "min": round(sorted_vals[0], 4),
                "max": round(sorted_vals[-1], 4),
            },
            "samples": values[:max_samples],
            "note": "Values are from {} profile ({}). Use with Survival tools for expression-survival analysis.{}".format(
                profile_id, expression_units, multi_sample_note
            ),
        }
        if duplicate_aliquot_warning is not None:
            result_data["duplicate_aliquot_warning"] = duplicate_aliquot_warning

        # Feature-55A-006: add top-level truncated flag so callers immediately see the dataset
        # is incomplete without parsing the note string.
        cohort_note = _cohort_note(cancer, study_id)
        if cohort_note:
            result_data["cohort_note"] = cohort_note
        response: Dict[str, Any] = {"status": "success", "data": result_data}
        if len(values) > max_samples:
            response["truncated"] = True
            response["truncation_note"] = (
                "Returning {ret} of {total} samples. Pass max_samples={total} "
                "(up to 2000) to retrieve the full dataset.".format(
                    ret=len(values[:max_samples]), total=len(values)
                )
            )
        return response

    @staticmethod
    def _study_counts(record):
        # type: (Dict[str, Any]) -> Dict[str, Any]
        """Per-modality sample counts, which `max()` of three of them hid.

        A study with 1,108 samples of which 982 are sequenced and 316 have
        HM27 methylation is three different studies depending on what is
        being asked, and `sample_count` was the largest of three numbers with
        no way to tell which modality it came from. cBioPortal's DETAILED
        projection names twelve of them.
        """
        keys = (
            ("all", "allSampleCount"),
            ("sequenced", "sequencedSampleCount"),
            ("cna", "cnaSampleCount"),
            ("mrna_rna_seq", "mrnaRnaSeqSampleCount"),
            ("mrna_rna_seq_v2", "mrnaRnaSeqV2SampleCount"),
            ("mrna_microarray", "mrnaMicroarraySampleCount"),
            ("mirna", "miRnaSampleCount"),
            ("methylation_hm27", "methylationHm27SampleCount"),
            ("rppa", "rppaSampleCount"),
            ("mass_spectrometry", "massSpectrometrySampleCount"),
            ("complete", "completeSampleCount"),
        )
        return {name: record.get(key) for name, key in keys if key in record}

    @classmethod
    def _study_fields(cls, record):
        # type: (Dict[str, Any]) -> Dict[str, Any]
        """The study attributes that decide whether a study can answer a question."""
        cancer_type = record.get("cancerType") or {}
        return {
            # What the cancer IS. `cancer_type_id` is "brca"; the name is
            # "Invasive Breast Carcinoma", and the record carries it.
            "cancer_type_name": cancer_type.get("name"),
            "cancer_type_short_name": cancer_type.get("shortName"),
            "cancer_type_parent": cancer_type.get("parent"),
            # Which assembly the study's coordinates are in. hg19 and hg38
            # are not interchangeable and nothing said which this was.
            "reference_genome": record.get("referenceGenome"),
            "import_date": record.get("importDate"),
            "public_study": record.get("publicStudy"),
            "groups": record.get("groups"),
            "treatment_count": record.get("treatmentCount"),
            "structural_variant_count": record.get("structuralVariantCount"),
            "sample_counts": cls._study_counts(record),
        }

    def _search_studies(self, arguments):
        # type: (Dict[str, Any]) -> Dict[str, Any]
        """Search cBioPortal studies by keyword."""
        keyword = (
            arguments.get("keyword")
            or arguments.get("cancer_type")
            or arguments.get("cancer")
            or arguments.get("query")  # Feature-40A-07
        )
        if not keyword:
            return {
                "status": "error",
                "error": "keyword is required (e.g., 'breast', 'lung', 'TCGA'). Also accepted: cancer_type, cancer, query.",
            }

        limit = min(int(arguments.get("limit", 20)), 100)
        # cBioPortal /api/studies does not support keyword filtering — fetch all and filter locally
        # Use DETAILED projection to get accurate sample counts (SUMMARY returns allSampleCount=1)
        data = self._api_get(
            "/studies",
            params={"projection": "DETAILED", "pageSize": 1000},
        )
        if data is None:
            return {"status": "error", "error": "Failed to search cBioPortal studies"}

        keyword_lower = keyword.lower()
        studies = []
        for s in data:
            name = s.get("name", "") or ""
            description = s.get("description", "") or ""
            study_id = s.get("studyId", "") or ""
            cancer_type_id = s.get("cancerTypeId", "") or ""
            # Filter: keyword must appear in name, description, studyId, or cancerTypeId
            if (
                keyword_lower in name.lower()
                or keyword_lower in description.lower()
                or keyword_lower in study_id.lower()
                or keyword_lower in cancer_type_id.lower()
            ):
                row = {
                    "study_id": study_id,
                    "name": name,
                    "description": description[:DESCRIPTION_CHARACTERS],
                    # The cut used to be silent at 200 characters, in the
                    # middle of a sentence.
                    "description_truncated": len(description) > DESCRIPTION_CHARACTERS,
                    "description_length": len(description),
                    "cancer_type_id": cancer_type_id,
                    "sample_count": max(
                        s.get("allSampleCount") or 0,
                        s.get("sequencedSampleCount") or 0,
                        s.get("cnaSampleCount") or 0,
                    )
                    or None,
                    "reference_pmid": s.get("pmid"),
                }
                row.update(self._study_fields(s))
                studies.append(row)
        total = len(studies)
        studies = studies[:limit]

        return {
            "status": "success",
            "data": {
                "keyword": keyword,
                "n_results": len(studies),
                "total_matches": total,
                "truncated": total > len(studies),
                "studies": studies,
            },
        }

    def _get_study_summary(self, arguments):
        # type: (Dict[str, Any]) -> Dict[str, Any]
        """Get summary statistics for a cancer study."""
        cancer = (
            arguments.get("cancer")
            or arguments.get("cancer_type")
            or arguments.get("study_id")  # Feature-40A-05
        )
        if not cancer:
            return {
                "status": "error",
                "error": "cancer is required (e.g., 'BRCA', 'LUAD'). Also accepted: cancer_type, study_id.",
            }

        study_id = self._resolve_study(cancer)

        # Fetch study info
        study_info = self._api_get("/studies/{}".format(study_id))
        if not study_info:
            return {"status": "error", "error": "Study '{}' not found".format(study_id)}

        # Fetch molecular profiles
        profiles = (
            self._api_get(
                "/studies/{}/molecular-profiles".format(study_id),
                params={"projection": "SUMMARY"},
            )
            or []
        )

        profile_summary = []
        for p in profiles:
            profile_summary.append(
                {
                    "profile_id": p.get("molecularProfileId"),
                    "name": p.get("name"),
                    "type": p.get("molecularAlterationType"),
                    # MRNA_EXPRESSION says what is measured; `datatype` says
                    # how it is expressed -- Z-SCORE, CONTINUOUS, DISCRETE --
                    # which decides whether a value can be compared across
                    # studies at all.
                    "datatype": p.get("datatype"),
                    "description": p.get("description"),
                    "show_profile_in_analysis_tab": p.get("showProfileInAnalysisTab"),
                    "patient_level": p.get("patientLevel"),
                }
            )

        # Fetch clinical attributes
        attrs = (
            self._api_get(
                "/studies/{}/clinical-attributes".format(study_id),
                params={"projection": "SUMMARY"},
            )
            or []
        )

        survival_attrs = [
            a
            for a in attrs
            if any(
                w in a.get("displayName", "").lower()
                for w in ["survival", "status", "month", "vital", "death", "recurrence"]
            )
        ]

        return {
            "status": "success",
            "data": {
                "study_id": study_id,
                "name": study_info.get("name"),
                "description": (study_info.get("description", "") or "")[:500],
                "description_truncated": len(study_info.get("description", "") or "")
                > 500,
                "cancer_type_id": study_info.get("cancerTypeId"),
                "sample_count": max(
                    study_info.get("allSampleCount") or 0,
                    study_info.get("sequencedSampleCount") or 0,
                    study_info.get("cnaSampleCount") or 0,
                )
                or None,
                "pmid": study_info.get("pmid"),
                "molecular_profiles": profile_summary,
                **self._study_fields(study_info),
                "survival_attributes": [
                    {"id": a.get("clinicalAttributeId"), "name": a.get("displayName")}
                    for a in survival_attrs
                ],
                "total_clinical_attributes": len(attrs),
                "available_tcga_types": sorted(TCGA_STUDY_MAP.keys()),
            },
        }
