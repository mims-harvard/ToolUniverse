"""PyPIPackageInspector finds the repository and says what it could not read."""

from types import SimpleNamespace

import pytest

from tooluniverse.pypi_package_inspector_tool import (
    PyPIPackageInspector,
    _repository_url,
)

pytestmark = pytest.mark.unit

GH = "https://github.com"


@pytest.mark.parametrize(
    "urls, expected",
    [
        # As published on PyPI on 2026-12-24.
        (
            {
                "issues": f"{GH}/pandas-dev/pandas/issues",
                "source": f"{GH}/pandas-dev/pandas",
            },
            "pandas-dev/pandas",
        ),
        (
            {
                "Funding": f"{GH}/sponsors/samuelcolvin",
                "Homepage": f"{GH}/pydantic/pydantic",
            },
            "pydantic/pydantic",
        ),
        ({"Changelog": f"{GH}/psf/black/blob/main/CHANGES.md"}, "psf/black"),
        ({"Bug Tracker": f"{GH}/a/b.git"}, "a/b"),
        ({"Docs": "https://example.org"}, None),
    ],
)
def test_owner_and_repository_are_read_from_any_github_link(urls, expected):
    assert _repository_url(urls, None) == (expected and f"{GH}/{expected}")


def _inspect(info, stats_status=200, github_status=200):
    asked = []

    def get(url, timeout=None):
        asked.append(url)
        if "pypi.org" in url:
            data, status = {"info": info, "releases": {}, "urls": []}, 200
        elif "pypistats" in url:
            data, status = {"data": {"last_month": 5_000_000}}, stats_status
        else:
            data, status = {"stargazers_count": 20_000}, github_status

        def raise_for_status():
            if status >= 400:
                raise RuntimeError(f"HTTP {status}")

        return SimpleNamespace(
            status_code=status, json=lambda: data, raise_for_status=raise_for_status
        )

    tool = PyPIPackageInspector({"name": "PyPIPackageInspector"})
    tool.session.get = get
    return tool.run({"package_name": "x"}), asked


PANDAS = {
    "name": "pandas",
    "license": None,
    "license_expression": "BSD-3-Clause",
    "project_urls": {"issues": f"{GH}/pandas-dev/pandas/issues"},
}


def test_an_issue_tracker_link_leads_to_the_repository(capsys):
    answer, asked = _inspect(PANDAS)
    assert asked[-1] == "https://api.github.com/repos/pandas-dev/pandas"
    assert answer["data"]["github_stats"]["stars"] == 20_000
    assert answer["data"]["pypi_metadata"]["license"] == "BSD-3-Clause"
    assert "could not be read" not in answer["data"]["recommendation"]
    assert capsys.readouterr().out == ""


def test_unread_statistics_are_not_reported_as_zero():
    answer, _ = _inspect(PANDAS, stats_status=429, github_status=403)
    data = answer["data"]
    assert data["download_stats"]["downloads_last_month"] is None
    assert "429" in data["download_stats"]["note"]
    assert "downloads and GitHub activity as zero" in data["recommendation"]


def test_a_package_without_project_links_is_inspected():
    answer, _ = _inspect({"name": "x", "project_urls": None, "description": None})
    assert answer["status"] == "success"
