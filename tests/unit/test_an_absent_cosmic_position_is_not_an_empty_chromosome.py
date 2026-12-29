"""COSMIC renders a genome position it does not hold as the separators alone.
Confirmed live: COSMIC_search_mutations terms="BRAF V600E" returns COSM228279452
with genome_position ":-" beside two siblings at "7:140453136-140453136". The
wrapper forwarded it as written, so a caller splitting the documented
chrom:start-stop form got an empty chromosome and empty coordinates that look
like real ones rather than an absence.
"""

from unittest.mock import patch

import pytest

from tooluniverse.cosmic_tool import COSMICTool

pytestmark = pytest.mark.unit

# The NLM Clinical Tables answer for "BRAF V600E", trimmed to the three records
# and the columns the wrapper reads. COSM228279452 is the one whose
# MutationGenomePosition the service returns as the separators alone.
# The NLM Clinical Tables answer for "BRAF V600E", trimmed to two records and
# the columns the wrapper reads: [total, codes, extraData, displayStrings], where
# extraData maps each column to one value per record. COSM228279452 is the record
# whose MutationGenomePosition the service returns as the separators alone.
_EXTRA = {
    "GeneName": ["BRAF", "BRAF"],
    "AccessionNumber": ["ENST00000646891", "ENST00000646891"],
    "MutationCDS": ["c.1799T>A", "c.1799T>A"],
    "MutationAA": ["p.V600E", "p.V600E"],
    "MutationDescription": ["Substitution - Missense", "Substitution - Missense"],
    "MutationGenomePosition": [":-", "7:140453136-140453136"],
    "MutationStrand": ["+", "+"],
    "Fathmm": ["PATHOGENIC", "PATHOGENIC"],
    "PubmedPMID": ["", ""],
    "PrimarySite": ["skin", "skin"],
    "PrimaryHistology": ["malignant_melanoma", "malignant_melanoma"],
    "HGNC_ID": ["1097", "1097"],
    "COSMIC_GENE_ID": ["COSG123", "COSG123"],
}
_PAYLOAD = [714, ["COSM228279452", "COSM26685155"], _EXTRA, [[], []]]


class FakeResponse:
    status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return _PAYLOAD


def _results():
    tool = COSMICTool(
        {"name": "COSMIC_search_mutations", "fields": {"operation": "search_mutations"}}
    )
    with patch("tooluniverse.cosmic_tool.requests.get", return_value=FakeResponse()):
        answer = tool.run({"terms": "BRAF V600E", "max_results": 6})
    assert answer.get("status") != "error", answer
    data = answer.get("data", answer)
    return data["results"]


def test_a_position_with_no_coordinates_is_reported_as_absent_not_as_empty_fields():
    """On main the row came back as genome_position ":-", which splits into an
    empty chromosome and empty coordinates that look like real ones."""
    rows = _results()
    positions = [r.get("genome_position") for r in rows]
    assert ":-" not in positions, positions
    assert None in positions
    # The sibling record's real position is untouched.
    assert "7:140453136-140453136" in positions
