# nih_reporter_tool.py
"""
NIH RePORTER tool for ToolUniverse.

RePORTER is NIH's public database of funded research: ~3 million grants
since 1985 with title, abstract, funding amount, institute, principal
investigator, and institution. ToolUniverse has no funding-landscape layer
today, only the science itself (papers, structures, sequences).

The API's text search parameter is `advanced_text_search` (a differently
named, differently structured sibling of the more obviously named
`text_search`, which is silently ignored and matches every record).

API: https://api.reporter.nih.gov/v2/projects/search
No authentication required.
"""

from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

REPORTER_URL = "https://api.reporter.nih.gov/v2/projects/search"

_SEARCH_FIELDS = "projecttitle,terms,abstracttext"

_INCLUDE_FIELDS = [
    "ProjectTitle",
    "ProjectNum",
    "CoreProjectNum",
    "ApplId",
    "FiscalYear",
    "ActivityCode",
    "FundingMechanism",
    "AwardAmount",
    "DirectCostAmt",
    "IndirectCostAmt",
    "Organization",
    "ContactPiName",
    "PrincipalInvestigators",
    "ProgramOfficers",
    "AgencyIcAdmin",
    "AgencyIcFundings",
    "ProjectStartDate",
    "ProjectEndDate",
    "AbstractText",
    "PhrText",
    "ProjectDetailUrl",
]


def _summarize(project: Dict[str, Any], include_text: bool = True) -> Dict[str, Any]:
    """Condense one RePORTER project record.

    ``include_text`` carries the two long free-text blocks, the scientific
    ``abstract`` and the Project Narrative ``public_health_relevance``. A
    single project record is asked for by its number and the text is the
    record, so ``_get_project`` always passes True. A search is not: measured
    live 2026-12-28, ``{"query": "base editing", "limit": 25}`` answered
    119,904 characters, of which ``abstract`` was 68,770 (57.4%) and
    ``public_health_relevance`` 15,639 (13.0%) -- 70.4% together. Against the
    hosted service's 50,000-character answer cap that is 9 of the 25 projects
    reaching the caller; without the two blocks all 25 do. The search
    description promises project_num and appl_id "for use with
    NIHReporter_get_project", not abstracts, so search omits them unless
    ``include_abstract`` asks, as PubMed_search_articles does.
    """
    org = project.get("organization") or {}
    agency = project.get("agency_ic_admin") or {}
    # RePORTER lists every investigator on a multi-PI award, each with the
    # profile_id that joins to that researcher's whole portfolio; the row used
    # to keep only contact_pi_name, which names one person on a team award and
    # cannot be joined to anything. Carry the full list and keep the contact
    # name for continuity.
    investigators = [
        {
            "profile_id": pi.get("profile_id"),
            "full_name": pi.get("full_name"),
            "is_contact_pi": pi.get("is_contact_pi"),
            "title": pi.get("title"),
        }
        for pi in (project.get("principal_investigators") or [])
    ]
    officers = [
        po.get("full_name") for po in (project.get("program_officers") or [])
    ]
    row = {
        "project_num": project.get("project_num"),
        # core_project_num groups every fiscal-year slice of one grant
        # (R01AG090773); project_num is this year's application
        # (5R01AG090773-03). A funding-landscape question about the life of a
        # grant has to group on the core number.
        "core_project_num": project.get("core_project_num"),
        "appl_id": project.get("appl_id"),
        "title": project.get("project_title"),
        "principal_investigator": project.get("contact_pi_name"),
        "principal_investigators": investigators,
        "program_officers": officers,
        "organization": org.get("org_name"),
        # RePORTER answers with eighteen organization fields and the row kept
        # one. Where the money went is half of what a funding-landscape
        # question asks -- "NIH spending in Massachusetts", "which
        # institutions work on this" -- and none of it was reachable. The
        # UEI and DUNS are what join an institution to any other dataset;
        # string-matching org_name does not, because the same institution
        # appears under several spellings.
        "organization_city": org.get("org_city"),
        "organization_state": org.get("org_state"),
        "organization_country": org.get("org_country"),
        "organization_zipcode": org.get("org_zipcode"),
        "organization_department_type": org.get("dept_type"),
        "organization_uei": org.get("primary_uei")
        or ((org.get("org_ueis") or [None])[0]),
        "organization_duns": org.get("primary_duns")
        or ((org.get("org_duns") or [None])[0]),
        "organization_ipf_code": org.get("org_ipf_code"),
        "funding_institute": agency.get("name"),
        # The per-IC breakdown: which institute(s) paid, and how much of the
        # award each one carried in each fiscal year. funding_institute names
        # only the administering IC.
        "agency_ic_fundings": project.get("agency_ic_fundings"),
        "activity_code": project.get("activity_code"),
        "funding_mechanism": project.get("funding_mechanism"),
        "fiscal_year": project.get("fiscal_year"),
        "award_amount": project.get("award_amount"),
        # award_amount is the total; direct vs indirect (F&A) is the split a
        # budget question turns on.
        "direct_cost_amt": project.get("direct_cost_amt"),
        "indirect_cost_amt": project.get("indirect_cost_amt"),
        "project_start_date": project.get("project_start_date"),
        "project_end_date": project.get("project_end_date"),
        "abstract": project.get("abstract_text"),
        # The Project Narrative / public-health relevance statement, a distinct
        # text field from the scientific abstract.
        "public_health_relevance": project.get("phr_text"),
        "project_detail_url": project.get("project_detail_url"),
    }
    if not include_text:
        # Both go or neither: dropping only `abstract` still leaves the
        # Project Narrative, 13.0% of the measured answer, and that 13% is
        # the difference between 24 and 25 of the 25 projects fitting.
        del row["abstract"]
        del row["public_health_relevance"]
    return row


@register_tool("NIHReporterTool")
class NIHReporterTool(BaseTool):
    """
    Tool for querying NIH RePORTER, the public database of NIH-funded
    research projects.

    Supports full-text search over titles, abstracts, and terms with
    optional fiscal-year and organization filters, and direct lookup of one
    project by its project number or application id.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 45)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "search_projects"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the RePORTER lookup."""
        try:
            if self.operation == "search_projects":
                return self._search_projects(arguments)
            if self.operation == "get_project":
                return self._get_project(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"RePORTER request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to NIH RePORTER. Check network.",
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {"status": "error", "error": f"RePORTER returned HTTP {code}"}
        except ValueError:
            return {
                "status": "error",
                "error": "RePORTER returned a non-JSON response",
            }
        except Exception as e:
            return {"status": "error", "error": f"Error querying RePORTER: {str(e)}"}

    def _search_projects(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Full-text search over NIH-funded project titles/abstracts/terms."""
        query = (arguments.get("query") or "").strip()
        if not query:
            return {
                "status": "error",
                "error": "query is required, e.g. 'CRISPR gene editing'.",
            }

        limit = arguments.get("limit")
        if not isinstance(limit, int) or limit <= 0:
            limit = 25
        limit = min(limit, 100)

        criteria: Dict[str, Any] = {
            "advanced_text_search": {
                "operator": "and",
                "search_field": _SEARCH_FIELDS,
                "search_text": query,
            }
        }

        fiscal_year = arguments.get("fiscal_year")
        if isinstance(fiscal_year, int):
            criteria["fiscal_years"] = [fiscal_year]

        organization = (arguments.get("organization") or "").strip()
        if organization:
            criteria["org_names"] = [organization]

        response = requests.post(
            REPORTER_URL,
            json={
                "criteria": criteria,
                "include_fields": _INCLUDE_FIELDS,
                "limit": limit,
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        results = payload.get("results") or []

        if not results:
            return {
                "status": "error",
                "error": f"No NIH-funded projects matching '{query}'"
                + (f" in fiscal year {fiscal_year}" if fiscal_year else "")
                + (f" at '{organization}'" if organization else "")
                + ".",
            }

        include_abstract = arguments.get("include_abstract") is True
        rows = [_summarize(p, include_text=include_abstract) for p in results]

        note = (
            "project_num or appl_id can be used with get_project for the full record."
        )
        if not include_abstract:
            note += (
                " abstract and public_health_relevance (the Project Narrative) "
                "are omitted from these rows -- they were 70% of the answer and "
                "pushed most projects out of it. Pass include_abstract=true to "
                "carry both, or fetch one project with "
                "NIHReporter_get_project, which always returns them."
            )

        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "query": query,
                "fiscal_year": fiscal_year,
                "organization": organization or None,
                "total_matching": (payload.get("meta") or {}).get("total"),
                "returned": len(rows),
                "include_abstract": include_abstract,
                "note": note,
                "source": "NIH RePORTER",
            },
        }

    def _get_project(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch one project by its project number or application id."""
        project_num = (arguments.get("project_num") or "").strip()
        appl_id = arguments.get("appl_id")

        if not project_num and not appl_id:
            return {
                "status": "error",
                "error": "Provide either project_num (e.g. '5R21EB036298-03') "
                "or appl_id (e.g. 11326711).",
            }

        criteria: Dict[str, Any] = {}
        if project_num:
            criteria["project_nums"] = [project_num]
        elif isinstance(appl_id, int):
            criteria["appl_ids"] = [appl_id]

        response = requests.post(
            REPORTER_URL,
            json={
                "criteria": criteria,
                "include_fields": _INCLUDE_FIELDS,
                "limit": 1,
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        results = payload.get("results") or []

        if not results:
            identifier = project_num or appl_id
            return {
                "status": "error",
                "error": f"No NIH RePORTER project found for '{identifier}'.",
            }

        return {
            "status": "success",
            # One record asked for by its own identifier: the abstract and the
            # Project Narrative are the record, so they always come back.
            "data": _summarize(results[0], include_text=True),
            "metadata": {
                "project_num": project_num or None,
                "appl_id": appl_id,
                "source": "NIH RePORTER",
            },
        }
