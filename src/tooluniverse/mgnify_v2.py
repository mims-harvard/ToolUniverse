"""Read MGnify's API v2 and hand its records on in the shape of v1.

MGnify deprecated v1 in June 2026: its data is frozen, it is to be turned off
"no earlier than September 1st 2026", and it answers slowly or with HTTP 500.
v2 is fast and current, but holds less for studies, analyses, genomes, samples
and biomes (https://docs.mgnify.org/src/docs/api.html). The tools for those ask
v1 first and use v2 when v1 does not answer, and then name what v2 leaves out.
"""

import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

V1_URL = "https://www.ebi.ac.uk/metagenomics/api/v1"
V2_URL = "https://www.ebi.ac.uk/metagenomics/api/v2"

V1_NOTE = (
    "Answered by MGnify API v1, whose data is frozen since June 2026: newer "
    "records and analyses of pipeline V6 are not in it."
)
V2_NOTE = (
    "MGnify API v1 did not give this answer, so it comes from API v2. The fields "
    "in fields_not_provided are empty because v2 does not have them, not because "
    "the record lacks them. v1 and v2 order and count records differently, so do "
    "not combine pages of one with pages of the other."
)

V2_STUDY_REMARK = (
    " v2 gives one biome per study and searches studies by title, where v1 gave "
    "every biome and also searched abstracts."
)
V2_SAMPLE_BIOME_REMARK = (
    " v2 knows the biome of only some samples, so this filter finds far fewer "
    "than v1 did."
)

STUDY_FIELDS_NOT_IN_V2 = (
    "data-origination",
    "public-release-date",
    "samples-count",
    "study-abstract",
    "centre-name",
)
ANALYSIS_FIELDS_NOT_IN_V2 = (
    "analysis-summary",
    "analysis-status",
    "complete-time",
    "last-update",
    "mgx-accession",
)

_RANKS = (
    "super kingdom",
    "kingdom",
    "phylum",
    "class",
    "order",
    "family",
    "genus",
    "species",
)
_RANK_OF_PREFIX = dict(zip(("sk", "k", "p", "c", "o", "f", "g", "s"), _RANKS))


def v1_records(answer: Any) -> Dict[str, Any]:
    """Return a v1 answer, or raise if it is anything else (a web page, v2)."""
    if not isinstance(answer, dict) or "data" not in answer:
        raise ValueError("MGnify API v1 answered without records")
    return answer


def page_of(
    url: str, params: Dict[str, Any], count: int, rows: List[Any]
) -> Dict[str, Any]:
    """Wrap one page of v2 rows as v1 did, with its totals and next link."""
    page, size = params["page"], params["page_size"]
    pages = max(1, -(-count // size))
    following = None
    if page < pages:
        following = f"{url}?{urlencode({**params, 'page': page + 1})}"
    return {
        "data": rows,
        "links": {"next": following},
        "meta": {"pagination": {"count": count, "page": page, "pages": pages}},
    }


def _accession(accessions: Optional[List[str]], pattern: str) -> Optional[str]:
    return next((a for a in accessions or [] if re.match(pattern, a)), None)


def _biome(record: Dict[str, Any]) -> Optional[Dict[str, str]]:
    lineage = (record.get("biome") or {}).get("lineage")
    return {"type": "biomes", "id": lineage} if lineage else None


def study(record: Dict[str, Any]) -> Dict[str, Any]:
    metadata = record.get("metadata") or {}
    attributes = {
        "accession": record["accession"],
        "study-name": record.get("title"),
        "bioproject": _accession(record.get("ena_accessions"), r"PRJ"),
        "secondary-accession": _accession(record.get("ena_accessions"), r"[ESD]RP"),
        "last-update": record.get("updated_at"),
        "is-private": False,  # v2 shows only public records without a login
    }
    if metadata.get("study_description"):
        attributes["study-abstract"] = metadata["study_description"]
    if metadata.get("center_name"):
        attributes["centre-name"] = metadata["center_name"]
    biome = _biome(record)
    return {
        "type": "studies",
        "id": record["accession"],
        "attributes": attributes,
        "relationships": {"biomes": {"data": [biome] if biome else []}},
        "links": {"self": f"{V2_URL}/studies/{record['accession']}"},
    }


def analysis(record: Dict[str, Any]) -> Dict[str, Any]:
    run = record.get("run") or {}
    sample = record.get("sample") or {}
    assembly = record.get("assembly") or {}

    def related(kind: str, accession: Optional[str]) -> Dict[str, Any]:
        return {"data": {"type": kind, "id": accession} if accession else None}

    attributes = {
        "accession": record["accession"],
        "pipeline-version": (record.get("pipeline_version") or "").lstrip("V") or None,
        "experiment-type": (record.get("experiment_type") or "").lower() or None,
        "is-private": False,
    }
    if run:
        attributes["instrument-platform"] = run.get("instrument_platform")
        attributes["instrument-model"] = run.get("instrument_model")
    return {
        "type": "analysis-jobs",
        "id": record["accession"],
        "attributes": attributes,
        "relationships": {
            "study": related("studies", record.get("study_accession")),
            "sample": related("samples", _sample_accession(sample)),
            "run": related("runs", run.get("accession")),
            "assembly": related("assemblies", assembly.get("accession")),
        },
        "links": {"self": f"{V2_URL}/analyses/{record['accession']}"},
    }


def genome(record: Dict[str, Any]) -> Dict[str, Any]:
    attributes = {
        key.replace("_", "-"): value
        for key, value in record.items()
        if key not in ("biome", "catalogue", "downloads", "updated_at")
    }
    attributes["last-update"] = record.get("updated_at")
    attributes["geographic-range"] = record.get("geographic_range") or []
    if record.get("nc_rnas") is not None:
        attributes["nc-rnas"] = int(record["nc_rnas"])
    return {
        "type": "genomes",
        "id": record["accession"],
        "attributes": attributes,
    }


def genome_search(taxonomy: str) -> str:
    """Turn a taxon name into a v2 search that finds the taxon itself.

    v1 matched a whole name at any rank. v2 looks for text anywhere, so
    "Bacteroides" would also find g__Cryptobacteroides.
    """
    name = taxonomy.strip()
    if "__" in name or ";" in name:
        return name
    return f"s__{name}" if " " in name else f"__{name};"


def _sample_accession(record: Dict[str, Any]) -> Optional[str]:
    """The ERS/SRS/DRS accession, which v1 used as a sample's id."""
    return _accession(record.get("ena_accessions"), r"[ESD]RS") or record.get(
        "accession"
    )


def sample(record: Dict[str, Any]) -> Dict[str, Any]:
    """Convert a sample; v2 keeps ENA's fields, with "" where ENA has no value."""
    found = {k: v for k, v in (record.get("metadata") or {}).items() if v != ""}

    def number(key: str) -> Any:
        try:
            return float(found[key])
        except (KeyError, TypeError, ValueError):
            return found.get(key)

    attributes = {
        "biosample": _accession(record.get("ena_accessions"), r"SAM"),
        "sample-name": found.get("sample_alias") or record.get("sample_title"),
        "sample-alias": found.get("sample_alias"),
        "sample-desc": found.get("description"),
        "latitude": number("lat"),
        "longitude": number("lon"),
        "geo-loc-name": found.get("country"),
        "collection-date": found.get("collection_date"),
        "host-tax-id": found.get("host_tax_id"),
        "species": found.get("host_scientific_name"),
        "environment-biome": found.get("environment_biome"),
        "environment-feature": found.get("environment_feature"),
        "environment-material": found.get("environment_material"),
        "last-update": record.get("updated_at"),
        "sample-metadata": [{"key": k, "value": v} for k, v in found.items()],
    }
    return {
        "type": "samples",
        "id": _sample_accession(record),
        "attributes": attributes,
        "relationships": {"biome": {"data": _biome(record)}},
    }


def biome(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "type": "biomes",
        "id": record["lineage"],
        "attributes": {"biome-name": record.get("biome_name")},
    }


def organism(record: Dict[str, Any], pipeline_version: Optional[str]) -> Dict[str, Any]:
    """Convert a taxon: "Bacteria::Acidobacteria|5.0" or "sk__Bacteria;k__;p__X"."""
    lineage, _, version = record["organism"].partition("|")
    if "__" in lineage:
        named = [part.partition("__") for part in lineage.split(";")]
        hierarchy = {_RANK_OF_PREFIX.get(p, p): name for p, _, name in named}
    elif lineage == "Unclassified":
        hierarchy = {}
    else:
        hierarchy = dict(zip(_RANKS, lineage.split(":")))
    rank, name = next(reversed(hierarchy.items()), (None, lineage))
    return {
        "id": lineage,
        "attributes": {
            "name": name,
            "rank": rank,
            "domain": hierarchy.get("super kingdom"),
            # v2 gives 0 for every taxon of a V6 analysis, although its own table
            # has the numbers; a taxon that was found was not found 0 times.
            "count": record.get("count") or None,
            "lineage": lineage,
            "pipeline-version": version or pipeline_version,
            "hierarchy": hierarchy,
        },
    }


_FORMAT_NAMES = {"gbk": "GenBank", "embl": "EMBL", "biom": "Biom"}


def download(record: Dict[str, Any]) -> Dict[str, Any]:
    alias = record["alias"]
    plain = re.sub(r"\.b?gz$", "", alias)
    extension = record.get("file_type")
    if extension in (None, "other"):
        extension = plain.rpartition(".")[2] if "." in plain else None
    return {
        "id": alias,
        "attributes": {
            "alias": alias,
            "description": {
                "label": record.get("short_description"),
                "description": record.get("long_description"),
            },
            "file-format": {
                "name": _FORMAT_NAMES.get(extension, (extension or "").upper()) or None,
                "extension": extension,
                "compression": plain != alias,
            },
            "group-type": record.get("download_type"),
        },
        "links": {"self": record.get("url")},
    }
