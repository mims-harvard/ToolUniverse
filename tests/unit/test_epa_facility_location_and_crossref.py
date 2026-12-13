"""EPA facility searches surface location, ownership and the FRS join key.

Measured live (2026-12):

* tri_facility rows carry pref_latitude/pref_longitude (decimal degrees),
  parent_co_name / standardized_parent_company (the owner), and
  epa_registry_id -- the FRS Registry ID that links a TRI facility to its
  Facility Registry Service record. EPA_search_tri_facilities dropped all of
  them, so a facility came back with no coordinates, no owner and no pointer
  to its full FRS record.
* frs_facility_site rows carry std_postal_code, std_county_name,
  epa_region_code and site_type_name. EPA_search_frs_facilities dropped the
  ZIP, county and region -- address fields the sibling TRI search already
  returns -- and the site type.

Guards assert the summarizers now carry these, red on origin/main.
"""

import pytest

from tooluniverse.epa_envirofacts_tool import (
    EPAFRSFacilitiesTool,
    EPATRIFacilitiesTool,
)

pytestmark = pytest.mark.unit


def test_tri_facility_surfaces_coords_parent_and_frs_crossref():
    """A TRI facility row surfaces coordinates, parent company and FRS id."""
    row = {
        "tri_facility_id": "90001BLCRL5500S",
        "facility_name": "BLUE CORAL INC, MCKAY CHEMICAL DIV",
        "state_abbr": "CA",
        "pref_latitude": 33.9866,
        "pref_longitude": 118.238222,
        "parent_co_name": "BLUE CORAL INC",
        "standardized_parent_company": None,
        "epa_registry_id": "110000621122",
        "frs_id": None,
    }
    out = EPATRIFacilitiesTool._summarize_facility(row)
    assert out["latitude"] == 33.9866
    assert out["longitude"] == 118.238222
    assert out["parent_company"] == "BLUE CORAL INC"
    assert out["frs_registry_id"] == "110000621122"


def test_tri_facility_normalises_na_parent_to_null():
    """A parent company reported as the 'NA' sentinel comes back as null."""
    out = EPATRIFacilitiesTool._summarize_facility(
        {"facility_name": "CUSTOM LITHOGRAPH", "parent_co_name": "NA"}
    )
    assert out["parent_company"] is None


def test_frs_facility_surfaces_zip_county_region_and_site_type():
    """An FRS facility row surfaces ZIP, county, EPA region and site type."""
    row = {
        "std_name": "NEWTON CITY OF",
        "state_code": "MA",
        "registry_id": "110049814322",
        "std_postal_code": "02459",
        "postal_code": "024591400",
        "std_county_name": "MIDDLESEX COUNTY",
        "county_name": "MIDDLESEX",
        "epa_region_code": "01",
        "site_type_name": "STATIONARY",
    }
    out = EPAFRSFacilitiesTool._summarize(row)
    assert out["zip_code"] == "02459"
    assert out["county"] == "MIDDLESEX COUNTY"
    assert out["epa_region"] == "01"
    assert out["site_type"] == "STATIONARY"
