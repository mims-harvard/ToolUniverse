"""
OpenAIRE dataset search tool for ToolUniverse.

Searches the OpenAIRE dataset index for European open science datasets
with optional funder and country filters.

API Documentation: https://graph.openaire.eu/docs/apis/graph-api/
"""

import requests
from .base_tool import BaseTool
from .openaire_graph import GRAPH_URL, MAX_RECORDS, search
from .tool_registry import register_tool


@register_tool("OpenAIREDatasetTool")
class OpenAIREDatasetTool(BaseTool):
    """Search OpenAIRE for European research datasets."""

    def run(self, arguments=None):
        arguments = arguments or {}
        keywords = (arguments.get("keywords") or "").strip()
        funder = arguments.get("funder")
        country = arguments.get("country")
        size = arguments.get("size", 10)
        page = arguments.get("page", 1)

        if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= 100:
            return {
                "status": "error",
                "error": {
                    "message": "Invalid size parameter",
                    "details": "size must be an integer between 1 and 100",
                },
            }
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return {
                "status": "error",
                "error": {
                    "message": "Invalid page parameter",
                    "details": "page must be a positive integer",
                },
            }

        if not keywords:
            return {
                "status": "error",
                "error": {
                    "message": "Missing required parameter: keywords",
                    "details": "Provide search keywords for dataset discovery.",
                },
            }

        if page * size > MAX_RECORDS:
            return {
                "status": "error",
                "error": {
                    "message": "Invalid page parameter",
                    "details": f"OpenAIRE lists only the first {MAX_RECORDS} matches (page * size)",
                },
            }

        try:
            total, records = search(
                "dataset",
                keywords,
                page,
                size,
                60,
                relProjectFundingShortName=funder,
                countryCode=country.upper() if country else None,
            )
        except requests.RequestException as exc:
            return {
                "status": "error",
                "error": {
                    "message": "OpenAIRE API request failed",
                    "details": str(exc),
                },
            }

        datasets = []
        for record in records:
            description = record["description"]
            if description and len(description) > 500:
                description = description[:497] + "..."
            datasets.append(
                {
                    "title": record["title"],
                    "description": description,
                    "creators": record["creators"],
                    "date": record["date"],
                    "publisher": record["publisher"],
                    "access_rights": record["access"],
                    "doi": record["doi"],
                    "subjects": record["subjects"],
                }
            )
        has_more = page * size < min(total, MAX_RECORDS)

        return {
            "status": "success",
            "data": {
                "keywords": keywords,
                "funder": funder,
                "country": country,
                "total_count": total,
                "returned": len(datasets),
                "datasets": datasets,
            },
            "metadata": {
                "source": "OpenAIRE",
                "api": GRAPH_URL,
                "page": page,
                "size": size,
                "returned": len(datasets),
                "total_results": total,
                "total_results_is_exact": True,
                "has_more": has_more,
                "next_page": page + 1 if has_more else None,
                "result_set_complete": page == 1 and len(datasets) == total,
            },
        }
