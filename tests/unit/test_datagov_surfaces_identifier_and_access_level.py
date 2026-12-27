"""DataGov_search_datasets dropped the dataset identifier and access level, and
silently cut the description.

Each Data.gov search hit carries:

* ``identifier`` - the dataset's persistent identifier, frequently a DOI
  (e.g. 'https://doi.org/10.23719/1408773'). The wrapper built a catalog page
  URL from the slug but never surfaced the DOI, which is how the dataset is
  cited and resolved.
* ``access_level`` - 'public', 'non-public' or 'restricted public'. A search
  can return a non-public record, and nothing else in the row disclosed it.

The wrapper also capped the description at 500 characters with no sign the text
had been cut. The cap is kept (results stay compact) but now disclosed with
``description_truncated`` and the full ``description_length``.

The record below mirrors a live EPA hit: a >500-char description, a DOI
identifier and a non-public access level.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.datagov_tool import DataGovTool

pytestmark = pytest.mark.unit

LONG_DESC = "Ambient air quality monitoring network metadata. " * 20  # > 500 chars

PKG = {
    "title": "Air Quality System (AQS) Monitoring Network",
    "description": LONG_DESC,
    "organization": {"slug": "epa", "name": "U.S. EPA"},
    "last_harvested_date": "2024-01-01",
    "keyword": ["air quality"],
    "dcat": {
        "distribution": [
            {"title": "data", "accessURL": "https://example.gov/d", "mediaType": "csv"}
        ]
    },
    "slug": "aqs-monitoring-network",
    "identifier": "https://doi.org/10.23719/1408773",
    "access_level": "non-public",
}

API_BODY = {"results": [PKG], "after": None, "sort": ""}


def _run():
    tool = DataGovTool({"name": "DataGov_search_datasets", "type": "DataGovTool"})
    resp = MagicMock(status_code=200)
    resp.json.return_value = API_BODY
    resp.raise_for_status.return_value = None
    with patch("tooluniverse.datagov_tool.requests.get", return_value=resp):
        return tool.run({"query": "air quality monitoring", "rows": 3})


def test_identifier_is_surfaced():
    ds = _run()["data"]["datasets"][0]
    assert ds.get("identifier") == "https://doi.org/10.23719/1408773"


def test_access_level_is_surfaced():
    ds = _run()["data"]["datasets"][0]
    assert ds.get("access_level") == "non-public"


def test_description_truncation_is_disclosed():
    ds = _run()["data"]["datasets"][0]
    assert len(ds["description"]) == 500
    assert ds.get("description_truncated") is True
    assert ds.get("description_length") == len(LONG_DESC)


def test_existing_fields_unchanged():
    ds = _run()["data"]["datasets"][0]
    assert ds["title"] == "Air Quality System (AQS) Monitoring Network"
    assert ds["organization"] == "epa"
    assert ds["resource_count"] == 1
