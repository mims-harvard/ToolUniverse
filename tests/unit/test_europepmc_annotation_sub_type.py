"""EuroPMC annotation rows dropped ``subType``.

For an "Accession Numbers" annotation, ``subType`` is the database the
accession belongs to (e.g. "NCT" for ClinicalTrials.gov, "GEO", "ENA",
"UniProt") -- the substance of that annotation. It was dropped, so an
accession came back with no indication of which registry it refers to.
"""

from unittest.mock import MagicMock, patch

from tooluniverse.europepmc_annotations_tool import (
    EuroPMCAnnotationsTool,
    _annotation_row,
)


def test_annotation_row_carries_sub_type():
    row = _annotation_row(
        {
            "exact": "NCT04372186",
            "type": "Accession Numbers",
            "subType": "NCT",
            "tags": [{"name": "NCT04372186", "uri": "urn:test:1"}],
        }
    )
    assert row["sub_type"] == "NCT"


def _response(annotations, article_type="Accession Numbers"):
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.json.return_value = [
        {
            "source": "MED",
            "extId": "33332779",
            "pmcid": "PMC7781101",
            "annotations": annotations,
        }
    ]
    return response


@patch("tooluniverse.europepmc_annotations_tool.requests.get")
def test_sub_type_reaches_the_caller(mock_get):
    mock_get.return_value = _response(
        [
            {
                "exact": "NCT04372186",
                "type": "Accession Numbers",
                "subType": "NCT",
                "tags": [{"name": "NCT04372186", "uri": "urn:test:1"}],
            }
        ]
    )
    tool = EuroPMCAnnotationsTool(
        {
            "name": "EuroPMCAnnot_get_annotations_by_type",
            "fields": {"endpoint_type": "batch_by_type"},
        }
    )
    data = tool.run(
        {"article_ids": "MED:33332779", "annotation_type": "Accession Numbers"}
    )["data"]
    row = data["articles"][0]["annotations"][0]
    assert row["sub_type"] == "NCT"
