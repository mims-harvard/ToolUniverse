"""Guard: an EOL taxon page must carry the fields that make each record usable.

Measured against a real /pages/1.0.json response shape. The pre-fix wrapper:

* dropped a text description's `title` / `subject`, so a "Distribution" block
  and a "Conservation Status" block came back indistinguishable;
* dropped a classification entry's `scientificName` and `sourceIdentifier`, so
  the per-source name -- the whole point of the classification list -- was
  gone, leaving only an opaque hierarchy_entry_id and a rank;
* dropped an image's `title`, `source` and `agents`, the attribution a
  CC-licensed image must carry.

Each assertion names the field and why it is the substance of the record, and
every one fails against origin/main's _get_page.
"""

from unittest.mock import patch

import pytest

from tooluniverse.eol_tool import EOLTool

pytestmark = pytest.mark.unit


def _tool():
    return EOLTool({"fields": {"endpoint": "pages"}})


_PAGE = {
    "taxonConcept": {
        "identifier": 1270491,
        "scientificName": "Panthera leo",
        "richness_score": 100.0,
        "vernacularNames": [{"vernacularName": "Lion", "language": "en"}],
        "synonyms": [],
        "dataObjects": [
            {
                "dataType": "http://purl.org/dc/dcmitype/StillImage",
                "title": "Male Lion - Maasai Mara",
                "mediaURL": "https://example.org/lion.jpg",
                "eolThumbnailURL": "https://example.org/lion_thumb.jpg",
                "rightsHolder": "David d'O",
                "license": "http://creativecommons.org/licenses/by-nc-sa/2.0/",
                "source": "https://www.flickr.com/photos/david_o/4887451773/",
                "agents": [
                    {"full_name": "David d'O", "role": "photographer"},
                    {"full_name": "Flickr Group", "role": "provider"},
                ],
                "description": "A male lion.",
            },
            {
                "dataType": "http://purl.org/dc/dcmitype/Text",
                "title": "Distribution",
                "subject": ["http://rs.tdwg.org/ontology/voc/SPMInfoItems#Distribution"],
                "description": "<p>Sub-Saharan Africa.</p>",
                "source": "https://en.wikipedia.org/wiki/Lion",
                "license": "http://creativecommons.org/licenses/by-sa/3.0/",
                "rightsHolder": "Wikipedia contributors",
                "language": "en",
            },
        ],
        "taxonConcepts": [
            {
                "identifier": 38900389,
                "scientificName": "Panthera leo nubica",
                "nameAccordingTo": "wikipedia CZ",
                "sourceIdentifier": "Q3241792",
                "taxonRank": "subspecies",
            }
        ],
    }
}


def test_page_surfaces_description_topic_classification_name_and_image_attribution():
    with patch("tooluniverse.eol_tool._eol_http_get", return_value=_PAGE):
        result = _tool().run({"page_id": 1270491})

    assert result["status"] == "success"
    data = result["data"]

    # A text description's topic label distinguishes one block from another.
    desc = data["descriptions"][0]
    assert desc["title"] == "Distribution"
    assert desc["subject"] == [
        "http://rs.tdwg.org/ontology/voc/SPMInfoItems#Distribution"
    ]
    assert desc["rights_holder"] == "Wikipedia contributors"
    assert desc["language"] == "en"

    # A classification's name is the point of the list; the source id joins out.
    cls = data["classifications"][0]
    assert cls["scientific_name"] == "Panthera leo nubica"
    assert cls["source_identifier"] == "Q3241792"

    # A CC image's attribution: caption, origin URL, and the agent list.
    img = data["images"][0]
    assert img["title"] == "Male Lion - Maasai Mara"
    assert img["source"] == "https://www.flickr.com/photos/david_o/4887451773/"
    assert [a["role"] for a in img["agents"]] == ["photographer", "provider"]
