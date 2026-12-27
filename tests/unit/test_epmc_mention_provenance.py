"""EPMC annotation mentions dropped ``frequency`` and ``fileName``.

Europe PMC answers ``frequency`` (how many times the term occurs in the
passage) and ``fileName`` (set only when the mention was found in a
supplementary file, not the article text). Both were dropped, so a term mined
four times from a supplementary Word document read the same as one found once
in the abstract. These are the same provenance fields the sibling
EuroPMCAnnotationsTool already surfaces.
"""

from unittest.mock import MagicMock, patch

from tooluniverse.epmc_annotations_tool import EPMCAnnotationsTool, _mention


def test_mention_carries_frequency_and_file_name():
    ann = {
        "prefix": "the ",
        "exact": "dor",
        "postfix": " gene",
        "section": "Supplementary material (http://purl.obolibrary.org/obo/IAO_0000326)",
        "provider": "Biostudies",
        "frequency": 4,
        "fileName": "1476-069X-12-103-S1.doc",
        "id": "urn:test:1",
    }
    m = _mention(ann)
    assert m["frequency"] == 4
    assert m["file_name"] == "1476-069X-12-103-S1.doc"


def _response(annotations):
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.json.return_value = [{"pmcid": "PMC1", "annotations": annotations}]
    return response


@patch("tooluniverse.epmc_annotations_tool.requests.get")
def test_supplementary_provenance_reaches_the_caller(mock_get):
    mock_get.return_value = _response(
        [
            {
                "type": "Chemicals",
                "exact": "polysaccharides",
                "section": "Supplementary material (http://purl.obolibrary.org/obo/IAO_0000326)",
                "provider": "Biostudies",
                "frequency": 4,
                "fileName": "1476-069X-12-103-S1.doc",
                "tags": [{"name": "polysaccharide", "uri": "urn:chebi:1"}],
            }
        ]
    )
    tool = EPMCAnnotationsTool(
        {"name": "EPMC_get_annotations", "fields": {"operation": "get_annotations"}}
    )
    data = tool.run({"pmcid": "PMC1"})["data"]
    mention = data["annotations"]["Chemicals"][0]["mentions"][0]
    assert mention["frequency"] == 4
    assert mention["file_name"] == "1476-069X-12-103-S1.doc"
