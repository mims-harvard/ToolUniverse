# cellxgene_discovery_tool.py
"""
CellxGene Discovery API tool for ToolUniverse.

Provides access to the CZI CellxGene Discovery API for browsing and searching
single-cell RNA-seq datasets and curated collections. Contains 2,000+ datasets
across tissues, diseases, and organisms with cell-type annotations.

API: https://api.cellxgene.cziscience.com/
No authentication required. Free public access.
"""

import re

import requests
from typing import Dict, Any, List
from .base_tool import BaseTool
from .species_forms import SCIENTIFIC, species_params


CXG_BASE_URL = "https://api.cellxgene.cziscience.com"


# A collection can list hundreds of authors and dozens of tissues across its
# datasets. Each summary list is capped at this and the full count reported.
AUTHORS_PER_COLLECTION = 25
TERMS_PER_COLLECTION = 25

# One dataset can annotate dozens of cell types (72 on the largest human
# embryonic dataset) and span dozens of developmental stages.
TERMS_PER_DATASET = 25


def _labels(record: Dict[str, Any], key: str) -> List[str]:
    """The distinct labels of one record's ontology list, in order.

    The Discover index writes some of these as ``[{"label": ..., ...}]`` and
    some, such as ``suspension_type``, as a bare list of strings.
    """
    labels: List[str] = []
    for term in record.get(key) or []:
        label = term.get("label") if isinstance(term, dict) else term
        if isinstance(label, str) and label and label not in labels:
            labels.append(label)
    return labels


def _term_filter(
    datasets: List[Dict[str, Any]], key: str, wanted: str
) -> tuple[List[Dict[str, Any]], bool]:
    """Datasets one of whose ``key`` labels matches ``wanted`` as a word.

    A bare substring made cell_type='T cell' match 'goblet cell',
    'myofibroblast cell' and 'premigratory neural crest cell': of the 1,172
    datasets it returned, 299 annotate no T cell at all. Matching at a word
    boundary keeps tissue='lung' matching 'lung parenchyma' and drops those.
    A fragment that is no whole word ('fibro') would then match nothing, so
    the plain substring is tried again when the boundary matches none, and
    the answer says for which filter that happened.

    Returns:
        tuple: the datasets kept, and whether the substring had to be used.
    """
    at_word = re.compile(r"\b" + re.escape(wanted), re.I)
    kept = [d for d in datasets if any(at_word.search(x) for x in _labels(d, key))]
    if kept:
        return kept, False
    low = wanted.lower()
    return [d for d in datasets if any(low in x.lower() for x in _labels(d, key))], True


def _matches_first(labels: List[str], wanted: str) -> List[str]:
    """The labels a filter matched, then the rest, so a cap cannot hide them."""
    if not wanted:
        return labels
    wanted = wanted.lower()
    hit = [label for label in labels if wanted in label.lower()]
    return hit + [label for label in labels if label not in hit]


def _publication(collection: Dict[str, Any]) -> Dict[str, Any]:
    """The paper a collection belongs to.

    `publisher_metadata` carries the journal, the year and the full author
    list -- 12 names on the retina collection -- and the row reported the
    DOI and the contact name only, so a collection could not be cited.
    """
    meta = collection.get("publisher_metadata")
    if not isinstance(meta, dict):
        return {}
    authors = [
        " ".join(
            part
            for part in (author.get("given"), author.get("family"))
            if isinstance(part, str) and part
        )
        or author.get("name")
        for author in (meta.get("authors") or [])
        if isinstance(author, dict)
    ]
    authors = [name for name in authors if name]
    return {
        "journal": meta.get("journal"),
        "publication_year": meta.get("published_year") or meta.get("year"),
        "publication_month": meta.get("published_month"),
        "publication_day": meta.get("published_day"),
        "is_preprint": meta.get("is_preprint"),
        "authors": authors[:AUTHORS_PER_COLLECTION],
        "author_count": len(authors),
        "authors_truncated": len(authors) > AUTHORS_PER_COLLECTION,
    }


def _ontology_terms(datasets: Any, key: str) -> Dict[str, Any]:
    """The distinct labels across a collection's datasets, with their ids.

    The sibling dataset-search handler reads these for each dataset; the
    collection row did not, so "which collections cover retina" could not be
    answered from a listing.
    """
    seen: Dict[str, Dict[str, Any]] = {}
    for dataset in datasets if isinstance(datasets, list) else []:
        if not isinstance(dataset, dict):
            continue
        for term in dataset.get(key) or []:
            if not isinstance(term, dict):
                continue
            label = term.get("label")
            if not label or label in seen:
                continue
            seen[label] = {
                "label": label,
                "ontology_term_id": term.get("ontology_term_id"),
            }
            if term.get("tissue_type"):
                seen[label]["tissue_type"] = term.get("tissue_type")
    rows = list(seen.values())
    return {
        "rows": rows[:TERMS_PER_COLLECTION],
        "total": len(rows),
        "truncated": len(rows) > TERMS_PER_COLLECTION,
    }


class CellxGeneDiscoveryTool(BaseTool):
    """
    Tool for CZI CellxGene Discovery API providing access to single-cell
    RNA-seq datasets and curated collections.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "list_collections")

    @species_params(organism=SCIENTIFIC)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the CellxGene Discovery API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"CellxGene Discovery API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to CellxGene Discovery API",
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            if code == 404:
                return {
                    "status": "error",
                    "error": f"Collection/dataset not found: {arguments.get('collection_id', '')}",
                }
            return {
                "status": "error",
                "error": f"CellxGene Discovery API HTTP error: {code}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying CellxGene Discovery: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint."""
        if self.endpoint == "list_collections":
            return self._list_collections(arguments)
        elif self.endpoint == "get_collection":
            return self._get_collection(arguments)
        elif self.endpoint == "search_datasets":
            return self._search_datasets(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _list_collections(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List curated single-cell collections."""
        limit = max(1, min(int(arguments.get("limit", 20)), 100))
        offset = max(0, int(arguments.get("offset", 0)))

        url = f"{CXG_BASE_URL}/curation/v1/collections"
        params = {"visibility": "PUBLIC"}
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        collections = response.json()

        total = len(collections)
        results = []
        for c in collections[offset : offset + limit]:
            datasets = c.get("datasets", [])
            # The /collections listing's datasets carry no cell_count, so this
            # sum was 0 on every row -- and a 0 reads as "no cells", not as
            # "the listing does not say". Report None when nothing counted,
            # and say how many of the datasets did.
            counted = [
                ds.get("cell_count")
                for ds in datasets
                if isinstance(ds, dict) and isinstance(ds.get("cell_count"), int)
            ]
            total_cells = sum(counted) if counted else None
            tissue_terms = _ontology_terms(datasets, "tissue")
            disease_terms = _ontology_terms(datasets, "disease")
            organism_terms = _ontology_terms(datasets, "organism")
            assay_terms = _ontology_terms(datasets, "assay")
            results.append(
                {
                    "collection_id": c.get("collection_id"),
                    "name": c.get("name"),
                    "description": c.get("description"),
                    "description_length": len(c.get("description") or ""),
                    "doi": c.get("doi"),
                    "contact_name": c.get("contact_name"),
                    "curator_name": c.get("curator_name"),
                    "consortia": c.get("consortia"),
                    "dataset_count": len(datasets),
                    "total_cells": total_cells,
                    "datasets_with_cell_count": len(counted),
                    "created_at": c.get("created_at"),
                    "collection_url": c.get("collection_url"),
                    "contact_email": c.get("contact_email"),
                    "published_at": c.get("published_at"),
                    "revised_at": c.get("revised_at"),
                    "publication": _publication(c),
                    "tissues": tissue_terms["rows"],
                    "tissue_count": tissue_terms["total"],
                    "tissues_truncated": tissue_terms["truncated"],
                    "diseases": disease_terms["rows"],
                    "disease_count": disease_terms["total"],
                    "organisms": organism_terms["rows"],
                    "assays": assay_terms["rows"],
                    "assay_count": assay_terms["total"],
                }
            )

        return {
            "status": "success",
            "data": {
                "total_collections": total,
                "returned": len(results),
                "offset": offset,
                "has_more": offset + len(results) < total,
                "truncated": offset + len(results) < total,
                "next_offset": offset + len(results)
                if offset + len(results) < total
                else None,
                "collections": results,
            },
            "metadata": {
                "source": "CZI CellxGene Discovery",
                "visibility": "PUBLIC",
            },
        }

    def _get_collection(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed collection information with datasets."""
        collection_id = arguments.get("collection_id", "")
        if not collection_id:
            return {
                "status": "error",
                "error": "collection_id is required (UUID format)",
            }

        url = f"{CXG_BASE_URL}/curation/v1/collections/{collection_id}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        c = response.json()

        datasets = []
        for ds in c.get("datasets", []):
            # Extract tissue/disease/organism labels
            tissues = [t.get("label") for t in ds.get("tissue", []) if t.get("label")]
            diseases = [d.get("label") for d in ds.get("disease", []) if d.get("label")]
            organisms = [
                o.get("label") for o in ds.get("organism", []) if o.get("label")
            ]
            cell_types = [
                ct.get("label") for ct in ds.get("cell_type", []) if ct.get("label")
            ]
            assays = [a.get("label") for a in ds.get("assay", []) if a.get("label")]

            datasets.append(
                {
                    "dataset_id": ds.get("dataset_id"),
                    "name": ds.get("title") or ds.get("name"),
                    "cell_count": ds.get("cell_count"),
                    "tissues": tissues,
                    "diseases": diseases,
                    "organisms": organisms,
                    "cell_types": cell_types,
                    "cell_type_count": len(cell_types),
                    "assays": assays,
                    "is_primary_data": ds.get("is_primary_data"),
                }
            )

        # The detail endpoint carries the same collection-level metadata the
        # listing does -- the paper, the aggregated tissue/disease/organism/
        # assay vocabularies with their ontology ids, the dates and the
        # contact fields. The return_schema already declares all of it, but
        # this handler returned eight of its twenty-two top-level fields, so an
        # agent that read the schema and asked for a collection's citation or
        # the tissues it covers got a record with neither. Build them here from
        # the same helpers the sibling listing handler uses.
        raw_datasets = c.get("datasets") or []
        counted = [
            ds.get("cell_count")
            for ds in raw_datasets
            if isinstance(ds, dict) and isinstance(ds.get("cell_count"), int)
        ]
        tissue_terms = _ontology_terms(raw_datasets, "tissue")
        disease_terms = _ontology_terms(raw_datasets, "disease")
        organism_terms = _ontology_terms(raw_datasets, "organism")
        assay_terms = _ontology_terms(raw_datasets, "assay")

        return {
            "status": "success",
            "data": {
                "collection_id": c.get("collection_id"),
                "name": c.get("name"),
                "description": c.get("description"),
                "doi": c.get("doi"),
                "contact_name": c.get("contact_name"),
                "contact_email": c.get("contact_email"),
                "collection_url": c.get("collection_url"),
                "published_at": c.get("published_at"),
                "revised_at": c.get("revised_at"),
                "publication": _publication(c),
                "links": c.get("links"),
                "dataset_count": len(datasets),
                "datasets_with_cell_count": len(counted),
                "datasets": datasets,
                "tissues": tissue_terms["rows"],
                "tissue_count": tissue_terms["total"],
                "tissues_truncated": tissue_terms["truncated"],
                "diseases": disease_terms["rows"],
                "disease_count": disease_terms["total"],
                "organisms": organism_terms["rows"],
                "assays": assay_terms["rows"],
                "assay_count": assay_terms["total"],
            },
            "metadata": {
                "source": "CZI CellxGene Discovery",
                "collection_id": collection_id,
            },
        }

    def _search_datasets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search single-cell datasets by tissue, disease, or organism."""
        tissue = arguments.get("tissue", "")
        disease = arguments.get("disease", "")
        organism = arguments.get("organism", "")
        cell_type = arguments.get("cell_type", "")
        limit = max(1, min(int(arguments.get("limit", 20)), 100))
        offset = max(0, int(arguments.get("offset", 0)))

        if not any([tissue, disease, organism, cell_type]):
            return {
                "status": "error",
                "error": "At least one search parameter required: tissue, disease, organism, or cell_type",
            }

        # Fetch full dataset index and filter
        url = f"{CXG_BASE_URL}/dp/v1/datasets/index"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        all_datasets = response.json()

        # Filter datasets
        filtered = all_datasets
        loose = []
        for key, wanted in (
            ("tissue", tissue),
            ("disease", disease),
            ("organism", organism),
            ("cell_type", cell_type),
        ):
            if not wanted:
                continue
            filtered, as_substring = _term_filter(filtered, key, wanted)
            if as_substring:
                loose.append(key)

        total = len(filtered)
        # Sort by cell count descending
        filtered.sort(key=lambda x: x.get("cell_count", 0) or 0, reverse=True)
        filtered = filtered[offset : offset + limit]

        results = []
        for d in filtered:
            tissues = _labels(d, "tissue")
            diseases = _labels(d, "disease")
            organisms = _labels(d, "organism")
            cell_types = _matches_first(_labels(d, "cell_type"), cell_type)
            assays = _labels(d, "assay")
            stages = _labels(d, "development_stage")
            results.append(
                {
                    "dataset_id": d.get("id"),
                    "name": d.get("name", ""),
                    "cell_count": d.get("cell_count"),
                    # cell_count counts every cell in the file; only the
                    # primary ones are this dataset's own measurement, the
                    # rest being cells it re-uses from another dataset.
                    "primary_cell_count": d.get("primary_cell_count"),
                    "is_primary_data": d.get("is_primary_data"),
                    "mean_genes_per_cell": d.get("mean_genes_per_cell"),
                    "collection_id": d.get("collection_id"),
                    "tissues": tissues,
                    "diseases": diseases,
                    "organisms": organisms,
                    # The annotated cell types. cell_type is one of this
                    # tool's own filters and the matching labels never
                    # reached the caller, so a search for "T cell" returned
                    # datasets with nothing in them naming a T cell. Capped,
                    # because one dataset annotates 72; a label matching the
                    # filter is listed before the cap.
                    "cell_types": cell_types[:TERMS_PER_DATASET],
                    "cell_type_count": len(cell_types),
                    "cell_types_truncated": len(cell_types) > TERMS_PER_DATASET,
                    # Which single-cell technology produced it -- the sibling
                    # collection handlers report this and the dataset search,
                    # the one place a caller compares datasets, did not.
                    "assays": assays,
                    "development_stages": stages[:TERMS_PER_DATASET],
                    "development_stage_count": len(stages),
                    "sexes": _labels(d, "sex"),
                    "suspension_types": _labels(d, "suspension_type"),
                    "explorer_url": d.get("explorer_url"),
                }
            )

        return {
            "status": "success",
            "data": {
                "total_matching": total,
                "returned": len(results),
                "offset": offset,
                "has_more": offset + len(results) < total,
                "truncated": offset + len(results) < total,
                "next_offset": offset + len(results)
                if offset + len(results) < total
                else None,
                "datasets": results,
            },
            "metadata": {
                "source": "CZI CellxGene Discovery",
                "filters": {
                    "tissue": tissue or None,
                    "disease": disease or None,
                    "organism": organism or None,
                    "cell_type": cell_type or None,
                },
                "filters_matched_as_substring": loose or None,
                **(
                    {
                        "filter_note": (
                            "No label matched "
                            + ", ".join(loose)
                            + " as a whole word, so the text was matched anywhere "
                            "inside a label instead; those rows may name "
                            "something else that merely contains it."
                        )
                    }
                    if loose
                    else {}
                ),
                "total_datasets_searched": len(all_datasets),
            },
        }
