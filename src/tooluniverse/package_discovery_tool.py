"""Dynamic package discovery and evaluation"""

import re

import requests
import time
from typing import Any, Dict, List, Optional, Tuple
from .base_tool import BaseTool
from .tool_registry import register_tool
from .utils import hoist_error


@register_tool("DynamicPackageDiscovery")
class DynamicPackageDiscovery(BaseTool):
    """Searches PyPI and evaluates packages dynamically based on requirements"""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.pypi_search_url = "https://pypi.org/pypi/{package}/json"
        self.pypi_search_api = "https://pypi.org/search/"
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "ToolUniverse-PackageDiscovery/1.0"})

        self._web_search_tool = None

    @property
    def web_search_tool(self):
        """The web search tool, made when a search first needs it."""
        if self._web_search_tool is None:
            from .web_search_tool import WebSearchTool

            self._web_search_tool = WebSearchTool({"name": "WebSearchTool"})
        return self._web_search_tool

    @web_search_tool.setter
    def web_search_tool(self, tool):
        self._web_search_tool = tool

    def _search_pypi_via_web(
        self, query: str, site_filter: bool = True, max_results: int = 10
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Search PyPI using web search tool.

        Returns the packages found and, when the search itself did not run, why
        not. A search that failed used to come back as an empty list, which
        ``run`` then reported as "No packages found" with status success -- so
        a search engine that was down read as "there is no such package".

        ``WebSearchTool`` reports every provider failing as status "success"
        with ``all_providers_failed`` and a ``warning``, so the status alone
        does not say whether a search happened; both are read.

        Its hits are under ``data["results"]`` and were looked for at the top
        level, where there have never been any -- so this tool could not find a
        package at all, whatever the search returned. The old place is still
        read, in case an older build of the search tool is in use.

        ``site_filter`` appends ``site:pypi.org``; some backends answer nothing
        at all for a ``site:`` query, so the caller can ask again without it.
        """
        try:
            result = self.web_search_tool.run(
                {
                    "query": f"{query} site:pypi.org" if site_filter else query,
                    "max_results": max_results,
                    "search_type": "python_packages",
                }
            )
        except Exception as e:
            print(f"⚠️ Web search for PyPI packages failed: {e}")
            return [], f"the web search raised {type(e).__name__}: {e}"

        if not isinstance(result, dict) or result.get("status") != "success":
            reason = ""
            if isinstance(result, dict):
                reason = str(result.get("error") or result.get("message") or "")
            return [], "the web search reported a failure" + (
                f": {reason}" if reason else ""
            )

        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        if data.get("all_providers_failed") or result.get("warning"):
            reason = str(result.get("warning") or data.get("warning") or "")
            return [], "no search provider answered" + (f": {reason}" if reason else "")

        packages = []
        seen = set()
        for item in data.get("results") or result.get("results") or []:
            url = item.get("url", "")
            if "pypi.org/project/" not in url:
                continue
            # A hit may name a version or carry a query string:
            # /project/biopython/1.83/ is the same package as /project/biopython/.
            pkg_name = re.split(r"[/?#]", url.split("/project/")[-1])[0]
            if not pkg_name or pkg_name.lower() in seen:
                continue
            seen.add(pkg_name.lower())
            packages.append(
                {
                    "name": pkg_name,
                    "source": "pypi_web",
                    "title": item.get("title", ""),
                    "snippet": item.get("snippet", ""),
                    "url": url,
                }
            )

        return packages, None

    def _evaluate_package(self, package_name: str) -> Dict[str, Any]:
        """Evaluate a package's suitability by fetching PyPI metadata"""
        try:
            response = self.session.get(
                self.pypi_search_url.format(package=package_name), timeout=10
            )

            if response.status_code == 200:
                data = response.json()
                info = data.get("info", {})
                urls = info.get("project_urls") or {}

                # Extract key metrics
                evaluation = {
                    "name": package_name,
                    "version": info.get("version"),
                    "description": info.get("summary", ""),
                    "author": info.get("author", ""),
                    "license": info.get("license", ""),
                    "home_page": info.get("home_page", ""),
                    "download_url": info.get("download_url", ""),
                    "requires_python": info.get("requires_python", ""),
                    "dependencies": info.get("requires_dist", []),
                    "classifiers": info.get("classifiers", []),
                    # Quality indicators
                    "has_docs": bool(urls.get("Documentation")),
                    "has_source": bool(urls.get("Source")),
                    "has_homepage": bool(info.get("home_page")),
                    "has_bug_tracker": bool(urls.get("Bug Reports")),
                    "project_urls": urls,
                    # Popularity indicators
                    "is_stable": "Development Status :: 5 - Production/Stable"
                    in info.get("classifiers", []),
                    "is_mature": "Development Status :: 6 - Mature"
                    in info.get("classifiers", []),
                    "has_tests": "Topic :: Software Development :: Testing"
                    in info.get("classifiers", []),
                    "is_typed": "Typing :: Typed" in info.get("classifiers", []),
                }

                # Calculate a basic quality score
                quality_score = 0
                if evaluation["has_docs"]:
                    quality_score += 20
                if evaluation["has_source"]:
                    quality_score += 15
                if evaluation["is_stable"] or evaluation["is_mature"]:
                    quality_score += 25
                if evaluation["has_tests"]:
                    quality_score += 15
                if evaluation["is_typed"]:
                    quality_score += 10
                if evaluation["has_homepage"]:
                    quality_score += 10
                if evaluation["has_bug_tracker"]:
                    quality_score += 5

                evaluation["quality_score"] = min(quality_score, 100)

                return evaluation
            else:
                return {
                    "name": package_name,
                    "error": f"HTTP {response.status_code}",
                    "quality_score": 0,
                }

        except Exception as e:
            return {"name": package_name, "error": str(e), "quality_score": 0}

    def _rank_packages(
        self, packages: List[Dict[str, Any]], requirements: str, functionality: str
    ) -> List[Dict[str, Any]]:
        """Rank packages by relevance and quality"""
        if not packages:
            return []

        # Filter out packages with errors
        valid_packages = [pkg for pkg in packages if "error" not in pkg]

        # Sort by quality score (descending)
        ranked = sorted(
            valid_packages, key=lambda x: x.get("quality_score", 0), reverse=True
        )

        # Add ranking metadata
        for i, pkg in enumerate(ranked):
            pkg["rank"] = i + 1
            pkg["reasoning"] = f"Quality score: {pkg.get('quality_score', 0)}/100"

        return ranked

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Dynamically discover and evaluate packages

        Args:
            requirements: Description of what's needed
            functionality: Specific functionality required
            constraints: Any constraints (Python version, license, etc.)
        """
        try:
            requirements = arguments.get("requirements", "")
            functionality = arguments.get("functionality", "")

            # Search for candidate packages
            search_query = f"{requirements} {functionality}".strip()
            print(f"🔍 Searching for packages: {search_query}")

            candidates, search_failed = self._search_pypi_via_web(search_query)

            if not candidates and not search_failed:
                # Some backends answer nothing at all for a "site:" query.
                candidates, search_failed = self._search_pypi_via_web(
                    search_query, site_filter=False, max_results=30
                )

            if search_failed:
                return {
                    "status": "error",
                    "error": (
                        f"No package search was carried out for '{search_query}': "
                        f"{search_failed}. Whether a package exists for this is "
                        "not known from this answer."
                    ),
                    "error_details": {
                        "type": "SearchUnavailable",
                        "query": search_query,
                        "retriable": True,
                    },
                }

            if not candidates:
                result = {
                    "status": "success",
                    "candidates": [],
                    "recommendation": None,
                    "message": "No packages found",
                }
                return {"status": "success", "data": result}

            print(f"📦 Found {len(candidates)} package candidates")

            # Evaluate each candidate
            evaluated = []
            for i, pkg in enumerate(candidates):
                print(f"  Evaluating {i + 1}/{len(candidates)}: {pkg['name']}")
                evaluation = self._evaluate_package(pkg["name"])
                # Merge web search info with PyPI evaluation
                evaluation.update({k: v for k, v in pkg.items() if k not in evaluation})
                evaluated.append(evaluation)

                # Rate limiting
                time.sleep(0.2)

            # Rank by suitability
            ranked = self._rank_packages(evaluated, requirements, functionality)

            # _rank_packages drops every candidate PyPI did not answer for, so
            # an empty ranking after a search that found candidates means the
            # metadata lookups failed -- not that there is no such package.
            not_evaluated = [
                {"name": pkg["name"], "error": pkg["error"]}
                for pkg in evaluated
                if "error" in pkg
            ]
            if not ranked:
                raise RuntimeError(
                    f"{len(not_evaluated)} candidate package(s) were found but PyPI "
                    f"answered for none of them: {not_evaluated[0]['name']}: "
                    f"{not_evaluated[0]['error']}"
                )

            top_recommendation = ranked[0]

            if top_recommendation:
                score = top_recommendation.get("quality_score", 0)
                print(
                    f"🏆 Top recommendation: {top_recommendation['name']} (score: {score})"
                )

            result = {
                "status": "success",
                "candidates": ranked,
                "recommendation": top_recommendation,
                "total_evaluated": len(evaluated),
                "not_evaluated": not_evaluated,
                "ranking_note": (
                    "Ordered by a score for packaging metadata (documentation, "
                    "source link, stability), not by fit to the request."
                ),
            }

            if arguments.get("constraints"):
                result["constraints_note"] = (
                    "The constraints were not applied; compare requires_python and "
                    "license of each candidate yourself."
                )

            return {"status": "success", "data": result}

        except Exception as e:
            error_result = {
                "status": "error",
                "error": str(e),
                "candidates": [],
                "recommendation": None,
            }

            return hoist_error(error_result)
