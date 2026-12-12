"""EBI interaction_details dropped the isoform and the note on each location.

A subcellularLocations group in the /proteins/interaction payload carries two
things besides its location terms: `molecule` names the isoform the group is
reported for, and `text` is the free-text localization note with its own
evidence. The flat `subcellular_locations` name list cannot carry either, and
`subcellular_location_records` was built without reading them -- so the isoform
attribution and the dynamic-localization notes were dropped without disclosure.

Confirmed live before the fix: TP53 (P04637) returns eight location groups,
seven of them scoped to a named isoform (Isoform 1-9) and seven carrying a
localization note such as "Translocates to mitochondria upon oxidative stress
(PubMed:22726440)"; none of the isoforms or notes reached the caller.
"""

from unittest.mock import patch

from tooluniverse.ebi_proteins_interactions_tool import EBIProteinsInteractionsTool


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


_PAYLOAD = [
    {
        "accession": "P04637",
        "name": "P53_HUMAN",
        "interactions": [
            {
                "accession1": "P04637",
                "accession2": "Q00987",
                "gene": "MDM2",
                "experiments": 117,
                "interactor1": "EBI-366083",
                "interactor2": "EBI-389668",
            }
        ],
        "subcellularLocations": [
            {
                "type": "SUBCELLULAR_LOCATION",
                "locations": [{"location": {"value": "Cytoplasm"}}],
                "text": [
                    {
                        "value": "Translocates to mitochondria upon oxidative stress",
                        "evidences": [
                            {
                                "code": "ECO:0000269",
                                "source": {"name": "PubMed", "id": "22726440"},
                            }
                        ],
                    }
                ],
            },
            {
                "type": "SUBCELLULAR_LOCATION",
                "molecule": "Isoform 1",
                "locations": [{"location": {"value": "Nucleus"}}],
                "text": [
                    {
                        "value": "Predominantly nuclear but localizes to the "
                        "cytoplasm when expressed with isoform 4"
                    }
                ],
            },
        ],
    }
]


def _run(arguments):
    tool = EBIProteinsInteractionsTool(
        {
            "name": "EBIProteins_get_interaction_details",
            "type": "EBIProteinsInteractionsTool",
            "fields": {"endpoint": "interaction_details"},
            "parameter": {"type": "object", "properties": {}},
        }
    )
    with patch(
        "tooluniverse.ebi_proteins_interactions_tool.requests.get",
        return_value=_FakeResponse(_PAYLOAD),
    ):
        return tool.run(arguments)


def test_location_records_carry_the_isoform_they_are_reported_for():
    records = _run({"accession": "P04637"})["data"]["subcellular_location_records"]

    by_location = {r["location"]: r for r in records}
    # The Nucleus row belongs to Isoform 1; the Cytoplasm row to no isoform.
    assert by_location["Nucleus"]["molecule"] == "Isoform 1"
    assert by_location["Cytoplasm"]["molecule"] is None


def test_location_records_carry_the_free_text_localization_note():
    records = _run({"accession": "P04637"})["data"]["subcellular_location_records"]
    by_location = {r["location"]: r for r in records}

    cyto = by_location["Cytoplasm"]
    assert cyto["notes"] == ["Translocates to mitochondria upon oxidative stress"]
    # The publication behind the note is surfaced too.
    assert cyto["note_evidences"][0]["id"] == "22726440"

    nucleus = by_location["Nucleus"]
    assert any("isoform 4" in note for note in nucleus["notes"])
