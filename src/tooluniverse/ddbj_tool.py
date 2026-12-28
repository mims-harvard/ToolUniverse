# ddbj_tool.py
"""
DNA Data Bank of Japan (DDBJ) Search REST API tool for ToolUniverse.

DDBJ is the third member of the International Nucleotide Sequence Database
Collaboration (INSDC), alongside NCBI/GenBank and EMBL-EBI/ENA. ToolUniverse
wraps the other two extensively; this tool covers the Japanese member, whose
DRA/BioProject/BioSample records include submissions that are mirrored late
or indexed differently elsewhere.

It also reaches JGA (Japanese Genotype-phenotype Archive) study metadata,
Japan's controlled-access human archive, and the GEA (Genomic Expression
Archive) and MetaboBank omics repositories.

Search (search_entries) uses the same DDBJ Search backend's listing API,
found via its OpenAPI spec after several guessed query-parameter names
(query, q, search, title) were all rejected outright with a 422 listing
the actual parameter name expected: `keywords`.

API: https://ddbj.nig.ac.jp/search/entry/{type}/{accession}.json
     https://ddbj.nig.ac.jp/search/api/entries/{type}
No authentication required for public metadata.
"""

import requests
from typing import Dict, Any, List
from .base_tool import BaseTool
from .http_utils import split_timeout
from .species_forms import TAXID, species_params
from .tool_registry import register_tool

DDBJ_BASE_URL = "https://ddbj.nig.ac.jp/search/entry"
DDBJ_SEARCH_URL = "https://ddbj.nig.ac.jp/search/api/entries"

# Accession prefix -> DDBJ entry type, used to auto-detect the route.
ACCESSION_PREFIXES = [
    ("PRJD", "bioproject"),
    ("PRJ", "bioproject"),
    ("SAMD", "biosample"),
    ("JGAS", "jga-study"),
    ("DRP", "sra-study"),
    ("DRX", "sra-experiment"),
    ("DRR", "sra-run"),
    ("DRS", "sra-sample"),
    ("E-GEAD", "gea"),
    ("MTBKS", "metabobank"),
]

VALID_TYPES = [
    "bioproject",
    "biosample",
    "sra-study",
    "sra-experiment",
    "sra-run",
    "sra-sample",
    "jga-study",
    "gea",
    "metabobank",
]


def _detect_type(accession: str) -> str:
    """Infer the DDBJ entry type from an accession prefix."""
    upper = accession.upper()
    for prefix, entry_type in ACCESSION_PREFIXES:
        if upper.startswith(prefix):
            return entry_type
    return ""


def _as_list(value: Any) -> List[Any]:
    """DDBJ returns scalar-ish fields as null, a scalar, or a list."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _publications(value: Any) -> List[Dict[str, Any]]:
    """DDBJ returns publications as a list of {id, title, date, reference, url}.

    The id is a DOI or PubMed id and the url resolves it; this is the record's
    literature provenance, and a get_entry answer that drops it leaves a
    caller unable to cite the study.
    """
    out = []
    for pub in _as_list(value):
        if isinstance(pub, dict):
            out.append(
                {
                    "id": pub.get("id"),
                    "title": pub.get("title"),
                    "date": pub.get("date"),
                    "reference": pub.get("reference"),
                    "url": pub.get("url"),
                }
            )
    return out


def _organizations(value: Any) -> List[str]:
    """DDBJ returns organization as a list of dicts; keep the names."""
    out = []
    for org in _as_list(value):
        if isinstance(org, dict) and org.get("name"):
            out.append(org["name"])
        elif isinstance(org, str):
            out.append(org)
    return out


def _organism(value: Any) -> Dict[str, Any]:
    """Normalize the organism field, which DDBJ returns as {identifier, name}."""
    if isinstance(value, dict):
        return {"name": value.get("name"), "taxonomy_id": value.get("identifier")}
    if isinstance(value, str):
        return {"name": value, "taxonomy_id": None}
    return {"name": None, "taxonomy_id": None}


def _bioproject_organism(raw: Dict[str, Any]) -> Dict[str, Any]:
    """BioProject records leave the top-level organism null.

    The organism sits in the submitted project XML instead, under
    properties.Project.Project.ProjectType.<ProjectTypeSubmission>.Target.Organism
    or, for umbrella projects, <ProjectTypeTopAdmin>.Organism, as
    {taxID, OrganismName}. Multispecies projects carry none.
    """
    try:
        project_type = raw["properties"]["Project"]["Project"]["ProjectType"]
    except (KeyError, TypeError):
        return {"name": None, "taxonomy_id": None}
    for kind in project_type.values() if isinstance(project_type, dict) else []:
        if not isinstance(kind, dict):
            continue
        target = kind.get("Target")
        for holder in (target, kind):
            organism = holder.get("Organism") if isinstance(holder, dict) else None
            if isinstance(organism, dict) and organism.get("OrganismName"):
                return {
                    "name": organism["OrganismName"],
                    "taxonomy_id": organism.get("taxID"),
                }
    return {"name": None, "taxonomy_id": None}


def _record_organism(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Top-level organism when DDBJ fills it, else the BioProject XML's."""
    organism = _organism(raw.get("organism"))
    if organism["name"] is None:
        return _bioproject_organism(raw)
    return organism


def _xref_type_counts(xrefs) -> dict:
    """How many linked records of each type, e.g. {"biosample": 4, "run": 12}."""
    counts: dict = {}
    for xref in xrefs if isinstance(xrefs, list) else []:
        if isinstance(xref, dict):
            key = xref.get("type") or "unknown"
            counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def _summarize_xrefs(xrefs: Any, limit: int = 25) -> List[Dict[str, Any]]:
    """Trim cross-references, which can run to thousands of runs per study."""
    items = xrefs if isinstance(xrefs, list) else []
    return [
        {
            "identifier": x.get("identifier"),
            "type": x.get("type"),
            "url": x.get("url"),
        }
        for x in items[:limit]
        if isinstance(x, dict)
    ]


@register_tool("DDBJTool")
class DDBJTool(BaseTool):
    """
    Tool for retrieving DDBJ records by accession.

    Supports BioProject, BioSample, DRA (study/experiment/run/sample), JGA
    study, GEA, and MetaboBank entries. The entry type is inferred from the
    accession prefix unless given explicitly. Also supports keyword search
    across any entry type, with optional organism and date-range filters.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        # DDBJ answers in about a second.
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation", "get_entry")

    @species_params(organism_taxid=TAXID)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the DDBJ API call."""
        try:
            if self.operation == "get_entry":
                return self._get_entry(arguments)
            elif self.operation == "get_cross_references":
                return self._get_cross_references(arguments)
            elif self.operation == "search_entries":
                return self._search_entries(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"DDBJ request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to DDBJ. Check network.",
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {"status": "error", "error": f"DDBJ returned HTTP {code}"}
        except ValueError:
            return {
                "status": "error",
                "error": "DDBJ returned a non-JSON response",
            }
        except Exception as e:
            return {"status": "error", "error": f"Error querying DDBJ: {str(e)}"}

    def _fetch(self, accession: str, entry_type: str) -> Dict[str, Any]:
        """Fetch one entry, returning either the record or an error dict."""
        accession = accession.strip()
        if not entry_type:
            entry_type = _detect_type(accession)
        if not entry_type:
            return {
                "status": "error",
                "error": f"Could not infer a DDBJ entry type from '{accession}'. "
                f"Pass entry_type explicitly. Valid types: {', '.join(VALID_TYPES)}. "
                "Accession prefixes: PRJD*=bioproject, SAMD*=biosample, "
                "DRP*=sra-study, DRX*=sra-experiment, DRR*=sra-run, "
                "DRS*=sra-sample, JGAS*=jga-study, E-GEAD*=gea, MTBKS*="
                "metabobank.",
            }
        if entry_type not in VALID_TYPES:
            return {
                "status": "error",
                "error": f"Unknown entry_type '{entry_type}'. "
                f"Valid types: {', '.join(VALID_TYPES)}.",
            }

        url = f"{DDBJ_BASE_URL}/{entry_type}/{accession}.json"
        response = requests.get(url, timeout=split_timeout(self.timeout))
        if response.status_code == 404:
            return {
                "status": "error",
                "error": f"No DDBJ {entry_type} record for accession '{accession}'. "
                "Check the accession and that the entry type matches its prefix.",
            }
        response.raise_for_status()
        return {"status": "success", "raw": response.json(), "entry_type": entry_type}

    def _get_entry(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Retrieve a DDBJ record and return its curated summary fields."""
        accession = arguments.get("accession")
        if not accession:
            return {
                "status": "error",
                "error": "accession is required, e.g. 'DRP000001' (DRA study), "
                "'PRJDB3490' (BioProject), or 'JGAS000001' (JGA study).",
            }

        fetched = self._fetch(accession, arguments.get("entry_type") or "")
        if fetched.get("status") == "error":
            return fetched

        raw = fetched["raw"]
        entry_type = fetched["entry_type"]
        organism = _record_organism(raw)

        return {
            "status": "success",
            "data": {
                "identifier": raw.get("identifier"),
                "type": raw.get("type") or entry_type,
                "title": raw.get("title"),
                "description": raw.get("description"),
                "organism": organism["name"],
                "taxonomy_id": organism["taxonomy_id"],
                "organization": _organizations(raw.get("organization")),
                "status_field": raw.get("status"),
                "accessibility": raw.get("accessibility"),
                "date_created": raw.get("dateCreated"),
                "date_modified": raw.get("dateModified"),
                "date_published": raw.get("datePublished"),
                "library_strategy": _as_list(raw.get("libraryStrategy")),
                "library_source": _as_list(raw.get("librarySource")),
                "library_selection": _as_list(raw.get("librarySelection")),
                "library_layout": raw.get("libraryLayout"),
                "library_name": raw.get("libraryName"),
                "library_construction_protocol": raw.get(
                    "libraryConstructionProtocol"
                ),
                "instrument_model": _as_list(raw.get("instrumentModel")),
                "platform": _as_list(raw.get("platform")),
                # Sample-defining descriptors (BioSample / DRA sample records).
                "strain": raw.get("strain"),
                "isolate": raw.get("isolate"),
                "host": raw.get("host"),
                "sample_model": _as_list(raw.get("model")),
                "collection_date": raw.get("collectionDate"),
                "geo_location": raw.get("geoLocName"),
                "publication": _publications(raw.get("publication")),
                "url": raw.get("url"),
                "cross_reference_count": len(raw.get("dbXrefs") or []),
                # A count on its own does not say what was counted. The types
                # are short, so they are summarised here; the records
                # themselves belong to the sibling tool, which is now named.
                "cross_reference_types": _xref_type_counts(raw.get("dbXrefs")),
                "cross_references_tool": (
                    "DDBJ_get_cross_references returns the linked records "
                    "themselves for this accession"
                ),
            },
            "metadata": {
                "accession": accession,
                "entry_type": entry_type,
                "source": "DNA Data Bank of Japan (DDBJ), INSDC member",
            },
        }

    def _get_cross_references(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List the linked DDBJ records for an accession.

        Useful for walking a study to its experiments, runs, and samples, or
        back to its BioProject.
        """
        accession = arguments.get("accession")
        if not accession:
            return {
                "status": "error",
                "error": "accession is required, e.g. 'DRP000001'.",
            }

        fetched = self._fetch(accession, arguments.get("entry_type") or "")
        if fetched.get("status") == "error":
            return fetched

        raw = fetched["raw"]
        all_xrefs = raw.get("dbXrefs") or []

        type_filter = arguments.get("reference_type")
        if type_filter:
            wanted = type_filter.lower()
            all_xrefs = [
                x
                for x in all_xrefs
                if isinstance(x, dict) and (x.get("type") or "").lower() == wanted
            ]

        limit = arguments.get("limit")
        if not isinstance(limit, int) or limit <= 0:
            limit = 25
        limit = min(limit, 200)

        counts: Dict[str, int] = {}
        for x in raw.get("dbXrefs") or []:
            if isinstance(x, dict):
                t = x.get("type") or "unknown"
                counts[t] = counts.get(t, 0) + 1

        return {
            "status": "success",
            "data": _summarize_xrefs(all_xrefs, limit),
            "metadata": {
                "accession": accession,
                "entry_type": fetched["entry_type"],
                "total_matching": len(all_xrefs),
                "counts_by_type": counts,
                "source": "DNA Data Bank of Japan (DDBJ), INSDC member",
            },
        }

    def _search_entries(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Keyword-search one DDBJ entry type, with optional filters."""
        entry_type = (arguments.get("entry_type") or "").strip()
        if entry_type not in VALID_TYPES:
            return {
                "status": "error",
                "error": f"entry_type is required and must be one of: "
                f"{', '.join(VALID_TYPES)}.",
            }

        keywords = (arguments.get("keywords") or "").strip()
        if not keywords:
            return {
                "status": "error",
                "error": "keywords is required, e.g. 'daptomycin resistance'.",
            }

        limit = arguments.get("limit")
        if not isinstance(limit, int) or limit <= 0:
            limit = 25
        limit = min(limit, 100)

        params: Dict[str, Any] = {"keywords": keywords, "perPage": limit}
        organism = arguments.get("organism_taxid")
        if organism:
            params["organism"] = str(organism).strip()

        response = requests.get(
            f"{DDBJ_SEARCH_URL}/{entry_type}", params=params, timeout=split_timeout(self.timeout)
        )
        response.raise_for_status()
        payload = response.json()
        items = payload.get("items") or []

        if not items:
            return {
                "status": "error",
                "error": f"No DDBJ {entry_type} entries matching "
                f"'{keywords}'"
                + (f" for organism taxid {organism}" if organism else "")
                + ".",
            }

        rows = [
            {
                "identifier": item.get("identifier"),
                "title": item.get("title"),
                "description": item.get("description"),
                "organism": _record_organism(item)["name"],
                "accessibility": item.get("accessibility"),
                "date_published": item.get("datePublished"),
            }
            for item in items
        ]

        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "entry_type": entry_type,
                "keywords": keywords,
                "organism_taxid": organism or None,
                "total_matching": (payload.get("pagination") or {}).get("total"),
                "returned": len(rows),
                "note": "identifier is what get_entry and get_cross_references expect.",
                "source": "DNA Data Bank of Japan (DDBJ), INSDC member",
            },
        }
