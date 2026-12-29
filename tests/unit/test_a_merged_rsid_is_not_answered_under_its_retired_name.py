"""dbSNP answered a retired rsID without saying it had been merged.

dbSNP retires an rsID by merging it into the refSNP it duplicates, and
esummary answers the retired id with the surviving record. The wrapper built
``refsnp_id`` from the INPUT rather than from the record, so the two identity
fields disagreed with nothing saying why.

Measured live (rs1982073 is merged into rs1800470, TGFB1 L10P):

    dbsnp_get_variant_by_rsid rs1982073 -> success, refsnp_id "rs1982073",
                                           snp_id 1800470
    dbsnp_get_frequencies     rs1982073 -> success, rsid echo "rs1982073",
                                           18 frequency rows, no snp_id at all

Raw esummary for uids 1982073 and 429358:
    1982073  snp_id=1800470  merged_sort='1'
    429358   snp_id=429358   merged_sort='0'

The variant is the right one -- a merge target is the same variant -- so this
is an undisclosed rename rather than a wrong record. It still has to be said,
because the caller is otherwise left citing an obsolete identifier.
"""

import copy

import pytest

from tooluniverse.dbsnp_tool import dbSNPGetFrequencies, dbSNPGetVariantByRsID

pytestmark = pytest.mark.unit

MERGED = {
    "status": "success",
    "data": {
        "result": {
            "1982073": {
                "uid": "1982073",
                "snp_id": 1800470,
                "merged_sort": "1",
                "chr": "19",
                "chrpos": "19:41354391",
                "chrpos_prev_assm": "19:41860296",
                "allele": "T",
                "snp_class": "snv",
                "clinical_significance": "",
                "genes": [{"name": "TGFB1"}],
                "global_mafs": [{"study": "1000Genomes", "freq": "C=0.3,/1502"}],
                "fxn_class": "missense_variant",
                "validated": "by-frequency",
            }
        }
    },
}

NOT_MERGED = {
    "status": "success",
    "data": {
        "result": {
            "429358": {
                "uid": "429358",
                "snp_id": 429358,
                "merged_sort": "0",
                "chr": "19",
                "chrpos": "19:44908684",
                "chrpos_prev_assm": "19:45411941",
                "allele": "C",
                "snp_class": "snv",
                "clinical_significance": "",
                "genes": [{"name": "APOE"}],
                "global_mafs": [{"study": "1000Genomes", "freq": "C=0.1505591/754"}],
                "fxn_class": "missense_variant",
                "validated": "by-frequency",
            }
        }
    },
}


def _run(cls, name, reply, rsid):
    tool = cls({"name": name, "type": name, "parameter": {"type": "object"}})
    # Deep-copied: the tool assigns its parsed payload over the reply's own
    # "data" key, which would otherwise mutate the shared fixture.
    tool._make_request = lambda endpoint, params=None, **kw: copy.deepcopy(reply)
    return tool.run({"rsid": rsid})


def test_the_record_not_the_input_names_the_variant():
    result = _run(dbSNPGetVariantByRsID, "dbSNPGetVariantByRsID", MERGED, "rs1982073")
    data = result["data"]

    # On origin/main refsnp_id was "rs1982073" -- the retired id, built from the
    # input -- sitting beside snp_id 1800470, and `merged` did not exist.
    assert data["refsnp_id"] == "rs1800470"
    assert data["snp_id"] == 1800470
    assert data["merged"] is True
    assert data["merged_into"] == "rs1800470"
    assert data["queried_rsid"] == "rs1982073"
    assert "rs1982073" in data["merge_note"] and "rs1800470" in data["merge_note"]
    # The envelope's own echo must not keep advertising the retired id either.
    assert result["rsid"] == "rs1800470"


def test_the_frequencies_path_discloses_the_merge_too():
    result = _run(dbSNPGetFrequencies, "dbSNPGetFrequencies", MERGED, "rs1982073")
    data = result["data"]

    # On origin/main this path reported only the rsID the caller typed and no
    # snp_id at all, so the merge was completely invisible beside 18 real rows.
    assert data["refsnp_id"] == "rs1800470"
    assert data["snp_id"] == 1800470
    assert data["merged"] is True
    assert data["merged_into"] == "rs1800470"
    assert result["rsid"] == "rs1800470"


@pytest.mark.parametrize(
    "cls,name",
    [
        (dbSNPGetVariantByRsID, "dbSNPGetVariantByRsID"),
        (dbSNPGetFrequencies, "dbSNPGetFrequencies"),
    ],
)
def test_a_live_rsid_is_not_reported_as_merged(cls, name):
    """A current rsID must gain no merge keys -- inventing a rename would be
    as misleading as hiding one."""
    data = _run(cls, name, NOT_MERGED, "rs429358")["data"]

    assert data["refsnp_id"] == "rs429358"
    assert data["merged"] is False
    assert "merged_into" not in data
    assert "merge_note" not in data
    assert "queried_rsid" not in data
