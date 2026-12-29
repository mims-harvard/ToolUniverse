"""gnomad_get_variant_populations returned one flat list of four different things.

gnomAD's `populations` is a single flat list that mixes gnomAD ancestry groups,
the same groups split by sex, sex totals, and -- in the v3/v4 genomes -- HGDP and
1000 Genomes reference panels and their sex splits. Nothing but the shape of the
`id` string told them apart, and the tool's own description promised only the ten
ancestry groups "plus `_XX`/`_XY` sex splits", i.e. 30 rows.

Confirmed live on GJB2 c.35delG (13-20189546-AC-A, gnomad_r4): the genome callset
returns 276 rows, and the highest `af` among them is `hgdp:tu_XY` at 0.0714 -- a
sex stratum of an HGDP reference panel of a few dozen people, eleven times the
overall genome frequency of 0.00627, and not a gnomAD ancestry group at all. That
is how a subpopulation maximum comes to be reported as a population frequency.
The correct ancestry-group maximum for the same variant is 0.0104.

Two more things the live list holds that the flat shape hid: gnomAD v2 spells
subcontinental subdivisions with the same underscore as the sex strata
(nfe_nwe, nfe_seu, eas_jpn, ... -- confirmed live on 13-20763685-AC-A under
gnomad_r2_1, where nfe and nfe_nwe sit side by side), and the v4 joint callset
sends a row with an EMPTY id whose ac/an are the whole callset's totals
(ac 11375 / an 1613482, equal to the joint totals) rather than a population's.

HTTP is mocked, so these run offline.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.gnomad_tool import gnomADGetVariantPopulations

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parent.parent.parent / "src/tooluniverse/data/gnomad_tools.json"
)

TOOL_CONFIG = {
    "type": "gnomADGetVariantPopulations",
    "name": "gnomad_get_variant_populations",
    "parameter": {
        "type": "object",
        "properties": {
            "variant_id": {"type": "string"},
            "dataset": {"type": "string"},
        },
        "required": ["variant_id"],
    },
}

# The live rows of GJB2 c.35delG's genome callset, trimmed to the levels under
# test: two ancestry groups with their sex splits, the sex totals, and the HGDP
# panel row that wins a naive maximum.
GENOME_POPULATIONS = [
    {"id": "remaining", "ac": 22, "an": 2106},
    {"id": "remaining_XX", "ac": 17, "an": 1044},
    {"id": "remaining_XY", "ac": 5, "an": 1062},
    {"id": "fin", "ac": 101, "an": 10562},
    {"id": "fin_XX", "ac": 27, "an": 2570},
    {"id": "fin_XY", "ac": 74, "an": 7992},
    {"id": "XX", "ac": 487, "an": 77638},
    {"id": "XY", "ac": 465, "an": 74244},
    {"id": "hgdp:tu", "ac": 1, "an": 20},
    {"id": "hgdp:tu_XY", "ac": 1, "an": 14},
    {"id": "1kg:yri", "ac": 0, "an": 216},
]


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200
        self.url = "https://gnomad.broadinstitute.org/api"
        self.text = ""

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _run(populations, joint=None):
    payload = {
        "data": {
            "variant": {
                "variant_id": "13-20189546-AC-A",
                "chrom": "13",
                "pos": 20189546,
                "ref": "AC",
                "alt": "A",
                "rsid": "rs80338939",
                "flags": [],
                "genome": {"ac": 952, "an": 151882, "populations": populations},
                "exome": None,
                "joint": joint,
            }
        }
    }
    tool = gnomADGetVariantPopulations(TOOL_CONFIG)
    tool.session.post = lambda *a, **k: _FakeResponse(payload)
    return tool.run({"variant_id": "13-20189546-AC-A"})


def test_a_naive_maximum_over_the_list_is_not_a_population_frequency():
    """The reference-panel sex stratum must be separable from the ancestry groups.

    On origin/main every row carried only {id, ac, an, af, homozygote_count,
    hemizygote_count}, so `row["grouping"]` raises KeyError and there is no way
    to tell `hgdp:tu_XY` from `fin` without re-parsing the id by hand. That is
    the failure this test pins.
    """
    rows = _run(GENOME_POPULATIONS)["data"]["genome"]["populations"]

    naive_max = max(rows, key=lambda r: r["af"] or 0)
    assert naive_max["id"] == "hgdp:tu_XY"
    assert naive_max["grouping"] == "reference_panel_by_sex"

    groups = [r for r in rows if r["grouping"] == "ancestry_group"]
    assert {r["id"] for r in groups} == {"remaining", "fin"}
    group_max = max(groups, key=lambda r: r["af"] or 0)
    assert group_max["id"] == "remaining"
    # The naive maximum is an order of magnitude above the honest one.
    assert naive_max["af"] > 5 * group_max["af"]


def test_every_row_names_its_population_its_level_and_its_sex():
    rows = {
        r["id"]: r for r in _run(GENOME_POPULATIONS)["data"]["genome"]["populations"]
    }

    assert rows["fin"]["ancestry"] == "Finnish (European)"
    assert rows["fin"]["sex"] is None
    assert rows["fin"]["cohort"] == "gnomad"

    assert rows["fin_XX"]["grouping"] == "ancestry_group_by_sex"
    assert rows["fin_XX"]["ancestry_id"] == "fin"
    assert rows["fin_XX"]["sex"] == "XX"

    # "remaining" looks like a population in the list and is not one.
    assert "not assigned to any ancestry group" in rows["remaining"]["ancestry"]

    assert rows["XY"]["grouping"] == "sex_total"
    assert rows["XY"]["ancestry_id"] is None

    assert rows["hgdp:tu"]["grouping"] == "reference_panel"
    assert rows["hgdp:tu"]["cohort"] == "hgdp"
    assert "Human Genome Diversity Project" in rows["hgdp:tu"]["ancestry"]
    assert rows["1kg:yri"]["cohort"] == "1kg"


def test_the_callset_says_the_list_mixes_levels_and_counts_them():
    genome = _run(GENOME_POPULATIONS)["data"]["genome"]
    assert genome["population_row_counts"] == {
        "ancestry_group": 2,
        "ancestry_group_by_sex": 4,
        "sex_total": 2,
        "reference_panel": 2,
        "reference_panel_by_sex": 1,
    }
    note = genome["populations_note"]
    assert "not a population frequency" in note
    assert "reference_panel" in note


def test_v2_subcontinental_subdivisions_are_not_mistaken_for_sex_strata():
    """nfe_nwe is a slice of nfe, not a sex of it, and both are in the list.

    A maximum over grouping == "ancestry_group" must not mix a parent group with
    a subdivision of itself, so the subdivisions get a grouping of their own.
    """
    # Imported here, not at module scope: on origin/main the helper does not
    # exist, and an ImportError at collection would hide the behavioural
    # failures the other tests in this file are pinning.
    from tooluniverse.gnomad_tool import describe_population_id

    assert describe_population_id("nfe_nwe")["sex"] is None
    assert describe_population_id("nfe_nwe")["grouping"] == "ancestry_subgroup"
    assert "North-western European" in describe_population_id("nfe_nwe")["ancestry"]
    assert describe_population_id("eas_jpn")["grouping"] == "ancestry_subgroup"
    assert describe_population_id("nfe_XX")["grouping"] == "ancestry_group_by_sex"
    assert describe_population_id("nfe_XX")["sex"] == "XX"


def test_gnomads_unlabelled_joint_row_is_not_presented_as_a_population():
    """The v4 joint callset sends an id-less row carrying the callset totals."""
    joint = {
        "ac": 11375,
        "an": 1613482,
        "populations": [
            {"id": "nfe", "ac": 4718, "an": 568268},
            {"id": "", "ac": 11375, "an": 1613482},
            {"id": "XX", "ac": 5829, "an": 812140},
        ],
    }
    rows = _run(GENOME_POPULATIONS, joint=joint)["data"]["joint"]["populations"]
    unlabelled = next(r for r in rows if r["id"] == "")
    assert unlabelled["grouping"] == "unlabelled"
    assert unlabelled["ancestry_id"] is None
    assert unlabelled["ancestry"] is None


def test_config_documents_the_mixed_levels():
    configs = json.loads(CONFIG_PATH.read_text())
    config = next(c for c in configs if c["name"] == "gnomad_get_variant_populations")
    description = config["description"]
    assert "hgdp:tu_XY" in description
    assert "grouping" in description

    branch = next(
        b
        for b in config["return_schema"]["oneOf"]
        if "genome" in (b.get("properties") or {})
    )
    genome = branch["properties"]["genome"]["properties"]
    assert "population_row_counts" in genome
    assert "populations_note" in genome
    row = genome["populations"]["items"]["properties"]
    for key in ("grouping", "ancestry_id", "ancestry", "sex", "cohort"):
        assert key in row, key
