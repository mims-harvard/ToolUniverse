"""ClinGen's actionability `geneOrVariant` is a comma-joined multi-gene field
("ATM,CHEK2", "GAMT,GATM,SLC6A8"), and the wrapper filtered it with a substring
test over the joined string. A substring test also matches a symbol that merely
occurs INSIDE another symbol.

Confirmed live before the repair:
    ClinGen_search_actionability {"gene": "ATM"} -> adult_count 5, pediatric_count 2
        adult row 5    geneOrVariant "GAMT,GATM,SLC6A8"  "Cerebral creatine deficiency syndromes"
        pediatric row 2 geneOrVariant "GATM"             "Morbidity due to creatine biosynthesis
                                                          deficiency (AGAT deficiency)"
    After: adult_count 4, pediatric_count 1.
A clinician asking whether ATM is actionable in a paediatric patient was told
there were two paediatric curations, one of them a creatine-transporter
curation. `_same_gene` in the same file already carried this exact warning for
the validity and dosage paths; the actionability paths never got it.

Also covered: ClinGen reports one variant's canonical allele id in two
spellings. The evidence repository's classifications path returned
"CAR:CA000387" while its summary path returned "CA000387", and the Allele
Registry REFUSES the prefixed form ("Canonical allele id must consist of prefix
'CA' or 'PA' and decimal number. Given value: 'CAR:CA000387'."), so an id copied
out of ClinGen_get_variant_classifications into ClinGenAllele_get_allele or
ClinGenAR_get_external_records failed with a bare HTTP 400.
"""

from unittest.mock import patch

import pytest

from tooluniverse.clingen_tool import ClinGenTool

pytestmark = pytest.mark.unit


# The ?flavor=flat actionability table as the service returns it, trimmed to the
# rows ATM's count turned on.
FLAT_TABLE = {
    "columns": ["docId", "geneOrVariant", "outcome"],
    "rows": [
        ["AC127", "ATM,CHEK2", "Breast Cancer (ATM)"],
        ["AC127", "ATM,CHEK2", "Breast cancer (CHEK2)"],
        ["AC1037", "GAMT,GATM,SLC6A8", "Cerebral creatine deficiency syndromes"],
        ["AC1037", "GATM", "Morbidity due to creatine biosynthesis deficiency"],
    ],
}


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _actionability_tool():
    return ClinGenTool(
        {
            "name": "ClinGen_get_actionability_adult",
            "fields": {"operation": "get_actionability_adult"},
        }
    )


def test_an_atm_query_does_not_return_gatm_curations():
    """Live before the repair: adult_count 5 for ATM, the fifth row being
    GAMT,GATM,SLC6A8; after, 4. With this four-row table, main returns all 4
    and the branch returns the 2 that really name ATM."""
    tool = _actionability_tool()
    with patch(
        "tooluniverse.clingen_tool.requests.get",
        return_value=FakeResponse(FLAT_TABLE),
    ):
        answer = tool.run({"gene": "ATM"})

    assert answer["status"] == "success"
    returned = [row["geneOrVariant"] for row in answer["data"]]
    assert returned == ["ATM,CHEK2", "ATM,CHEK2"]
    assert answer["total"] == 2


def test_a_panel_curation_is_still_found_by_each_of_its_own_genes():
    tool = _actionability_tool()
    with patch(
        "tooluniverse.clingen_tool.requests.get",
        return_value=FakeResponse(FLAT_TABLE),
    ):
        for gene, expected in (
            ("CHEK2", ["ATM,CHEK2", "ATM,CHEK2"]),
            ("GATM", ["GAMT,GATM,SLC6A8", "GATM"]),
            ("SLC6A8", ["GAMT,GATM,SLC6A8"]),
        ):
            answer = tool.run({"gene": gene})
            assert [row["geneOrVariant"] for row in answer["data"]] == expected, gene


@pytest.mark.parametrize(
    "spelling", ["CAR:CA000387", "CAID:CA000387", "car:CA000387", " CAR: CA000387 "]
)
def test_a_prefixed_canonical_allele_id_reaches_the_registry_in_the_form_it_takes(
    spelling,
):
    """Asserting on the URL the wrapper builds: the registry refuses the
    prefixed spelling outright, so on main this request went to
    /allele/CAR:CA000387 and came back as a bare HTTP 400."""
    from tooluniverse.clingen_ar_tool import ClinGenARTool

    asked = {}

    def fake_get(url, **_kwargs):
        asked["url"] = url
        return FakeResponse({"@id": "http://reg.genome.network/allele/CA000387"})

    tool = ClinGenARTool(
        {
            "name": "ClinGenAR_get_external_records",
            "fields": {"endpoint": "get_external_records"},
        }
    )
    with patch("tooluniverse.clingen_ar_tool.requests.get", side_effect=fake_get):
        tool.run({"allele_id": spelling})

    assert asked["url"].endswith("/allele/CA000387"), asked["url"]


def test_one_variant_is_reported_under_one_canonical_allele_id():
    """ClinGen_get_variant_classifications reported "CAR:CA000387" while its
    summary path reported "CA000387" for the same variant, and only the second
    works in the Allele Registry."""
    from tooluniverse.clingen_tool import canonical_allele_id

    assert canonical_allele_id("CAR:CA000387") == "CA000387"
    assert canonical_allele_id("CA000387") == "CA000387"
