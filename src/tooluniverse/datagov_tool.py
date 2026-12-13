"""
Data.gov search tool for ToolUniverse.

Searches the US federal open data catalog (catalog.data.gov) for datasets
from EPA, CDC, Census, NIH, USDA, NOAA, and 100+ other federal agencies.

The legacy CKAN /api/3/action/package_search endpoint was retired in 2025;
the catalog now serves a Solr-backed JSON search at /search?_format=json
with different param names: the search text is `q` (a `_q` parameter is
silently ignored and lists the same datasets for every query), the page size
is `per_page` (`rows` is ignored) and the agency filter is `org_slug` (an
`organization` parameter is ignored). This tool talks to the new endpoint and
normalises the response into the same {datasets:[{title, description,
organization, ...}], total_count, returned} shape the previous CKAN
version emitted, so callers don't see a behavioural change.
"""

import requests
from .base_tool import BaseTool
from .tool_registry import register_tool

DATAGOV_SEARCH = "https://catalog.data.gov/search"
_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36 ToolUniverse/DataGov"
    ),
    "Accept": "application/json,*/*;q=0.8",
}


@register_tool("DataGovTool")
class DataGovTool(BaseTool):
    """Search US federal open data catalog (Data.gov) for datasets."""

    def run(self, arguments=None):
        arguments = arguments or {}
        query = (arguments.get("query") or "").strip()
        organization = arguments.get("organization")
        rows = max(1, min(int(arguments.get("rows", 10)), 100))
        after = arguments.get("after")

        if not query:
            return {
                "status": "error",
                "error": {
                    "message": "Missing required parameter: query",
                    "details": "Provide a search query string.",
                },
            }

        params = {"q": query, "_format": "json", "per_page": rows}
        # Pages are cursor-based: pass the previous response's next_after.
        if after:
            params["after"] = after
        slug = None
        if organization:
            # The endpoint filters on the organization *slug* ('epa', 'noaa',
            # 'hhs'). Older docs used '<agency>-gov' names, which match nothing,
            # so a trailing '-gov' is dropped.
            slug = str(organization).strip().lower()
            if slug.endswith("-gov"):
                slug = slug[: -len("-gov")]
            params["org_slug"] = slug

        try:
            resp = requests.get(
                DATAGOV_SEARCH, params=params, headers=_BROWSER_HEADERS, timeout=30
            )
            resp.raise_for_status()
            body = resp.json()
        except requests.RequestException as exc:
            return {
                "status": "error",
                "error": {
                    "message": "Data.gov API request failed",
                    "details": str(exc),
                },
            }
        except ValueError as exc:
            return {
                "status": "error",
                "error": {
                    "message": "Data.gov API returned non-JSON response",
                    "details": str(exc),
                },
            }

        results = body.get("results") or []
        datasets = []
        for pkg in results:
            org = pkg.get("organization") or {}
            # The Solr response stores 'distribution_titles' (a flat list of
            # resource titles) — the old CKAN response had a full 'resources'
            # array. Reconstruct a thin resources list from what's available.
            dcat = pkg.get("dcat") or {}
            resources = []
            distributions = dcat.get("distribution") or []
            for dist in distributions:
                if not isinstance(dist, dict):
                    continue
                resources.append(
                    {
                        "name": dist.get("title"),
                        "url": dist.get("accessURL") or dist.get("downloadURL"),
                        "format": dist.get("format") or dist.get("mediaType"),
                        "description": dist.get("description"),
                    }
                )

            full_description = pkg.get("description") or ""
            datasets.append(
                {
                    "title": pkg.get("title", ""),
                    "description": full_description[:500] or None,
                    # The description is capped at 500 chars to keep results
                    # compact; disclose when that happened and the full length
                    # so a caller knows the text was cut rather than ended.
                    "description_truncated": len(full_description) > 500,
                    "description_length": len(full_description) or None,
                    "organization": org.get("slug") or org.get("name"),
                    "organization_title": org.get("name"),
                    "metadata_modified": pkg.get("last_harvested_date"),
                    "tags": pkg.get("keyword") or [],
                    "resources": resources,
                    "resource_count": len(resources),
                    "url": (
                        f"https://catalog.data.gov/dataset/{pkg['slug']}"
                        if pkg.get("slug")
                        else None
                    ),
                    # The dataset's own persistent identifier - frequently a
                    # DOI (e.g. 'https://doi.org/10.23719/1390082') - which the
                    # slug-based catalog URL above only approximates.
                    "identifier": pkg.get("identifier"),
                    # Access level reported by the catalog: 'public',
                    # 'non-public' or 'restricted public'. A search can return
                    # a non-public record, and nothing else in the row says so.
                    "access_level": pkg.get("access_level"),
                }
            )

        metadata = {"source": "Data.gov (Solr search)", "api": DATAGOV_SEARCH}
        if slug and not results:
            metadata["note"] = (
                f"No datasets for organization slug '{slug}'. Slugs are short agency "
                "names such as 'epa', 'noaa', 'nasa', 'hhs', 'usda', 'census', 'doi', "
                "'energy'; NIH, CDC and FDA datasets are filed under 'hhs'."
            )
        return {
            "status": "success",
            "data": {
                "query": query,
                "organization": organization,
                # This cursor API does not return a total-hit count.
                "total_count": None,
                "returned": len(datasets),
                "page_size": rows,
                "after": after,
                "has_more": bool(body.get("after")),
                "next_after": body.get("after"),
                "datasets": datasets,
            },
            "metadata": metadata,
        }
