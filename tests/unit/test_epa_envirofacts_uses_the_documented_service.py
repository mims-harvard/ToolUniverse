"""EPA Envirofacts was queried through the service name EPA no longer documents.

Measured 2026-12-28 for tri_facility/state_abbr/MA/rows/0:2/JSON:

    https://data.epa.gov/efservice/...     HTTP 200, 4368 bytes
    https://data.epa.gov/dmapservice/...   HTTP 200, 4368 bytes, `cmp` IDENTICAL

EPA's current Envirofacts Data Service API documentation names `dmapservice`
throughout and `efservice` not once, with no deprecation notice on the latter.
So this is a documented-name fix, not a broken address being repaired: both
work today.

Offline: `_fetch`/`_fetch_count` are patched and the path they were given is
what is asserted.
"""

from unittest.mock import patch

import pytest

from tooluniverse.epa_envirofacts_tool import (
    EFSERVICE,
    EPAFRSFacilitiesTool,
    EPATRIFacilitiesTool,
)

pytestmark = pytest.mark.unit

DOCUMENTED = "https://data.epa.gov/dmapservice"


def test_the_service_constant_is_the_documented_one():
    assert EFSERVICE == DOCUMENTED
    assert "efservice" not in EFSERVICE


@pytest.mark.parametrize(
    "cls, name",
    [
        (EPATRIFacilitiesTool, "EPA_search_tri_facilities"),
        (EPAFRSFacilitiesTool, "EPA_search_frs_facilities"),
    ],
)
def test_a_state_search_is_sent_to_the_documented_service(cls, name):
    tool = cls({"name": name})
    with (
        patch.object(tool, "_fetch_count", return_value=1) as count,
        patch.object(
            tool, "_fetch", return_value=[{"state_code": "MA", "registry_id": "1"}]
        ) as fetch,
    ):
        result = tool.run({"state": "MA", "limit": 1})

    assert result["status"] == "success"
    for call in (count.call_args, fetch.call_args):
        path = call.args[0]
        assert path.startswith(DOCUMENTED + "/"), path
        assert "/efservice/" not in path


def test_a_lookup_by_column_is_sent_to_the_documented_service():
    tool = EPATRIFacilitiesTool(
        {
            "name": "EPA_get_tri_facility_chemical_releases",
            "fields": {
                "table": "tri_reporting_form",
                "lookup_column": "tri_facility_id",
                "lookup_param": "tri_facility_id",
                "row_kind": "reporting_form",
            },
        }
    )
    with (
        patch.object(tool, "_fetch_count", return_value=1),
        patch.object(
            tool, "_fetch", return_value=[{"tri_facility_id": "15902CCKRN75BRI"}]
        ) as fetch,
    ):
        tool.run({"tri_facility_id": "15902CCKRN75BRI", "limit": 1})

    assert fetch.call_args.args[0].startswith(DOCUMENTED + "/")
