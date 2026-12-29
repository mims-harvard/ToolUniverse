"""MIBiG_list_clusters wrote the catalogue's size into its own description.

The repository grows with every MIBiG release, so a number in the description
is wrong as soon as it is committed -- it has already been 3,013 and then
3,234, and on 2026-12-28 the endpoint served 3,234 entries. The tool counts
what the endpoint actually sent on each call and reports it as
metadata.total_in_repository, so the description names no number and points at
that field instead.
"""

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.mibig_tool import MIBiGRepositoryTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"
#: "3,013", "3234", "3 013" -- any written-out catalogue size.
A_COUNT = re.compile(r"\d[\d,\u00a0 ]{3,}")


def _config():
    tools = json.loads((DATA / "mibig_tools.json").read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == "MIBiG_list_clusters")


def test_the_description_names_no_catalogue_size():
    description = _config()["description"]
    assert not A_COUNT.search(description), (
        "the description states a catalogue size, which goes stale with the "
        "next MIBiG release"
    )
    assert "metadata.total_in_repository" in description


def test_the_description_says_where_the_size_comes_from():
    description = _config()["description"]
    assert "total_in_repository" in description
    assert "served" in description


def _run(entries, arguments):
    response = MagicMock(status_code=200)
    response.json.return_value = entries
    response.raise_for_status.return_value = None
    with patch("tooluniverse.mibig_tool.requests.get", return_value=response):
        return MIBiGRepositoryTool(_config()).run(arguments)


def test_the_size_reported_is_the_size_the_endpoint_served():
    entries = [
        {"accession": f"BGC{i:07d}", "organism": "Streptomyces sp.", "products": []}
        for i in range(37)
    ]
    result = _run(entries, {"limit": 5})
    assert result["status"] == "success"
    assert result["metadata"]["total_in_repository"] == 37
    assert result["metadata"]["total_results"] == 37
    assert result["metadata"]["returned"] == 5
    assert result["metadata"]["has_more"] is True

    # A bigger catalogue is reported as bigger, with no number baked in.
    assert (
        _run(entries + entries, {"limit": 5})["metadata"]["total_in_repository"]
        == len(entries) * 2
    )
