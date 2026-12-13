import requests
from typing import Dict, Any, Optional
from urllib.parse import urlencode
from .base_tool import BaseTool
from .tool_registry import register_tool

CDC_DATA_BASE_URL = "https://data.cdc.gov"
CDC_CATALOG_URL = "https://api.us.socrata.com/api/catalog/v1"
CDC_DOMAIN = "data.cdc.gov"


@register_tool("CDCRESTTool")
class CDCRESTTool(BaseTool):
    """CDC Data.CDC.gov REST API tool (Socrata-based open data portal)."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint_template = tool_config["fields"]["endpoint"]

    def _build_url(self, arguments: Dict[str, Any]) -> str:
        """Build the full CDC Data API URL with path parameters and query string."""
        endpoint = self.endpoint_template

        # Replace path parameters
        if "{dataset_id}" in endpoint:
            if "dataset_id" not in arguments:
                raise ValueError("dataset_id is required")
            endpoint = endpoint.replace("{dataset_id}", arguments["dataset_id"])

        url = f"{CDC_DATA_BASE_URL}{endpoint}"

        # Build query parameters (Socrata API format)
        query_params = {}

        # Handle search query
        if "search_query" in arguments and arguments["search_query"]:
            query_params["$q"] = arguments["search_query"]

        # Handle category
        if "category" in arguments and arguments["category"]:
            query_params["category"] = arguments["category"]

        # A full SoQL query string ($query) must carry its own LIMIT/OFFSET/etc;
        # Socrata rejects mixing $query with the discrete $limit/$where/... params.
        soql_query = arguments.get("soql_query")

        # _build_url backs 3 registered tool names (search_datasets/get_dataset/
        # aggregate) with different declared `limit` defaults (e.g. get_dataset
        # default=100). Read the per-instance declared default instead of
        # hardcoding one limit for all three, or get_dataset silently returns
        # fewer rows than documented whenever `limit` is omitted.
        declared_limit_default = (
            self.tool_config.get("parameter", {})
            .get("properties", {})
            .get("limit", {})
            .get("default", 50)
        )
        limit = arguments.get("limit", declared_limit_default)
        if limit and not soql_query:
            query_params["$limit"] = (
                min(limit, 1000) if "views.json" in endpoint else min(limit, 50000)
            )

        # Handle offset ($offset in Socrata)
        offset = arguments.get("offset", 0)
        if offset and not soql_query:
            query_params["$offset"] = offset

        # Handle WHERE clause
        if "where_clause" in arguments and arguments["where_clause"]:
            query_params["$where"] = arguments["where_clause"]

        # Handle ORDER BY
        if "order_by" in arguments and arguments["order_by"]:
            query_params["$order"] = arguments["order_by"]

        # Handle SoQL aggregation parameters (Socrata SODA $select/$group).
        # These only take effect on the /resource/{id}.json endpoint; the legacy
        # /api/views/{id}/rows.json endpoint silently ignores them.
        if "select_clause" in arguments and arguments["select_clause"]:
            query_params["$select"] = arguments["select_clause"]

        if "group_clause" in arguments and arguments["group_clause"]:
            query_params["$group"] = arguments["group_clause"]

        if "having_clause" in arguments and arguments["having_clause"]:
            query_params["$having"] = arguments["having_clause"]

        # Full SoQL query string ($query). When provided it overrides the other
        # SoQL clauses, so drop them to avoid Socrata "cannot mix" errors.
        if soql_query:
            for clause in ("$select", "$where", "$group", "$having", "$order"):
                query_params.pop(clause, None)
            query_params["$query"] = soql_query

        # Add query string
        if query_params:
            url += "?" + urlencode(query_params)

        return url

    @staticmethod
    def _error(message: str) -> Dict[str, Any]:
        """Build a standard error envelope with a top-level ``error`` key.

        Keeps the legacy ``data.error`` field for backward compatibility while
        also exposing ``error`` at the top level so the return_schema oneOf
        error branch matches.
        """
        return {"status": "error", "error": message, "data": {"error": message}}

    def _search_catalog(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search the dataset catalog through Socrata's Discovery API.

        ``/api/views.json`` cannot search: it ignores ``$q``, ``q``, ``$limit`` and
        ``$offset`` and lists all ~1,500 datasets in a fixed order whatever the
        text, so the search text goes to the Discovery API instead.
        """
        props = self.tool_config.get("parameter", {}).get("properties", {})
        limit = arguments.get("limit") or props.get("limit", {}).get("default", 50)
        params = {
            "domains": CDC_DOMAIN,
            "search_context": CDC_DOMAIN,
            "only": "datasets",
            "limit": max(1, min(int(limit), 1000)),
            "offset": int(arguments.get("offset") or 0),
        }
        if arguments.get("search_query"):
            params["q"] = arguments["search_query"]
        if arguments.get("category"):
            params["categories"] = arguments["category"]
        try:
            resp = requests.get(CDC_CATALOG_URL, params=params, timeout=30)
            resp.raise_for_status()
            body = resp.json()
        except requests.exceptions.RequestException as e:
            return self._error(f"Request failed: {str(e)}")
        except ValueError as e:
            return self._error(f"Failed to parse JSON: {str(e)}")

        datasets = []
        for hit in body.get("results", []):
            resource = hit.get("resource", {})
            classification = hit.get("classification", {})
            datasets.append(
                {
                    "id": resource.get("id"),
                    "name": resource.get("name"),
                    "description": resource.get("description"),
                    "category": classification.get("domain_category"),
                    "tags": classification.get("domain_tags"),
                    "updated_at": resource.get("updatedAt"),
                    "data_updated_at": resource.get("data_updated_at"),
                    "download_count": resource.get("download_count"),
                    "columns": resource.get("columns_name"),
                    # `columns` are display labels ("Data As Of"); they cannot be
                    # used in a SoQL $select/$where/$group. The queryable field
                    # names ("data_as_of") the sibling cdc_data_get_dataset /
                    # cdc_data_aggregate tools need are columns_field_name, and
                    # the per-column datatypes say which are numeric for
                    # aggregation -- both were dropped, so a discovered dataset
                    # could not actually be queried from this result.
                    "column_field_names": resource.get("columns_field_name"),
                    "column_datatypes": resource.get("columns_datatype"),
                    # `type` distinguishes a queryable tabular dataset from a
                    # chart/map/story/filtered view; `provenance` (official vs
                    # community) and `attribution` are the dataset's source.
                    "type": resource.get("type"),
                    "provenance": resource.get("provenance"),
                    "attribution": resource.get("attribution"),
                    "link": hit.get("permalink") or hit.get("link"),
                }
            )
        return {
            "status": "success",
            "data": datasets,
            "metadata": {
                "source": "CDC Data.CDC.gov (Socrata Discovery API)",
                "endpoint": CDC_CATALOG_URL,
                "query": arguments,
                "total_matches": body.get("resultSetSize", len(datasets)),
            },
        }

    def _make_request(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Make HTTP request to CDC Data API."""
        if "views.json" in self.endpoint_template:
            return self._search_catalog(arguments)
        try:
            url = self._build_url(arguments)
        except ValueError as e:
            return self._error(str(e))

        try:
            resp = requests.get(url, timeout=30)
            resp.raise_for_status()
            data = resp.json()

            return {
                "status": "success",
                "data": data,
                "metadata": {
                    "source": "CDC Data.CDC.gov",
                    "endpoint": url.split("?")[0],
                    "query": arguments,
                },
            }
        except requests.exceptions.RequestException as e:
            detail = ""
            resp_obj = getattr(e, "response", None)
            if resp_obj is not None:
                detail = f" ({(resp_obj.text or '')[:300]})"
            return self._error(f"Request failed: {str(e)}{detail}")
        except ValueError as e:
            return self._error(f"Failed to parse JSON: {str(e)}")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the CDC Data tool."""
        # Validate required parameters
        if "{dataset_id}" in self.endpoint_template:
            if "dataset_id" not in arguments:
                return self._error("dataset_id is required")

        return self._make_request(arguments)
