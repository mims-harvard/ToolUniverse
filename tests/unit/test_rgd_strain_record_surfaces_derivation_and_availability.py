"""RGD strain records dropped how the strain was built and whether it exists.

The RGD ``/strains/all`` record carries, on a large share of the 4,752-strain
catalog, how the strain was derived and what distinguishes it -- the zygosity
of the alteration (``geneticStatus``, 779 strains), the engineering method
that made a mutant (``modificationMethod``, 1,234, e.g. "CRISPR/Cas9"), the
chromosome carrying a congenic/introgressed segment (``chrAltered``, 1,573),
the inbreeding generation (``inbredGen``, 874) and the coat colour (``color``,
1,163) -- plus the originating lab (``origination``, 4,219).

It also carries the obtainability detail in ``lastStatusObject`` (2,233
strains): whether live animals, cryopreserved embryos or sperm are available.
The wrapper instead returned ``availability``, which is null on every record
``/strains/all`` answers, so the structured obtainability flags never reached
the caller -- for a strain catalog whose whole point is sourcing a model.

All of these are now surfaced. This guard fails on the pre-fix projection,
which emitted none of these keys.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.rgd_strain_tool import RGDStrainTool

pytestmark = pytest.mark.unit

# Shapes mirror live /strains/all records: SHR (inbred, coat colour, inbreeding
# generation), a CRISPR mutant (method/chromosome/zygosity/originating lab) and
# a strain with the lastStatusObject obtainability block.
_CATALOG = [
    {
        "rgdId": 61000,
        "symbol": "SHR",
        "strainTypeName": "inbred",
        "color": "Albino",
        "inbredGen": "F70 (NIH 1989)",
        "origin": "Okamoto 1963 from outbred Wistar Kyoto rats.",
        "lastStatus": "Unknown",
        "availability": None,
    },
    {
        "rgdId": 152985692,
        "symbol": "WAG-Cd247",
        "strainTypeName": "mutant",
        "modificationMethod": "CRISPR/Cas9",
        "chrAltered": "11",
        "geneticStatus": "Homozygous",
        "origination": "Genome Editing Rat Resource Center, "
        "Medical College of Wisconsin.",
        "lastStatus": "Live Animals (as of 2022-06-08)",
        "availability": None,
        "lastStatusObject": {
            "liveAnimals": True,
            "cryopreservedEmbryo": False,
            "cryopreservedSperm": False,
            "cryorecovery": False,
        },
    },
]


def _tool(operation):
    RGDStrainTool._STRAIN_RECORDS = _CATALOG
    return RGDStrainTool({"name": "x", "fields": {"operation": operation}})


def teardown_function(_):
    RGDStrainTool._STRAIN_RECORDS = None


def test_get_strain_surfaces_derivation_fields():
    """How the strain was built is surfaced, not dropped."""
    data = _tool("get_strain").run({"symbol": "WAG-Cd247"})["data"]
    assert data["modification_method"] == "CRISPR/Cas9"
    assert data["chromosome_altered"] == "11"
    assert data["genetic_status"] == "Homozygous"
    assert data["origination"].startswith("Genome Editing Rat Resource Center")


def test_get_strain_surfaces_inbred_and_colour():
    """Coat colour and inbreeding generation reach the caller."""
    data = _tool("get_strain").run({"symbol": "SHR"})["data"]
    assert data["coat_color"] == "Albino"
    assert data["inbred_generation"] == "F70 (NIH 1989)"


def test_get_strain_surfaces_structured_availability():
    """The obtainability flags in lastStatusObject are surfaced.

    ``availability`` is null from this endpoint; the real obtainability is the
    structured detail, which a caller sourcing a model needs.
    """
    data = _tool("get_strain").run({"symbol": "WAG-Cd247"})["data"]
    detail = data["availability_detail"]
    assert detail == {
        "live_animals": True,
        "cryopreserved_embryo": False,
        "cryopreserved_sperm": False,
        "cryorecovery": False,
    }
    # A record with no lastStatusObject yields null, not a fabricated block.
    shr = _tool("get_strain").run({"symbol": "SHR"})["data"]
    assert shr["availability_detail"] is None


def test_search_rows_carry_the_same_fields():
    """Search rows use the same projection and carry the new fields."""
    rows = _tool("search_strains").run({"query": "WAG-Cd247"})["data"]
    assert rows and rows[0]["modification_method"] == "CRISPR/Cas9"
