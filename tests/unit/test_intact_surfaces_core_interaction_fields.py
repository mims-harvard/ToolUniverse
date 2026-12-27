"""Guard: the IntAct EBI-Search path must surface the core fields of the
interaction record, not just its name and the participant descriptions.

Measured against a live EBI Search IntAct response for interaction
EBI-714308-EBI-366083 (query P04637 / the interaction id itself): the
``intact-interactions`` domain exposes the participants' molecule names and
accessions, their host organism, the gene names, the confidence/MI score, the
supporting PubMed IDs and a resolvable IntAct link -- all retrievable, all
carrying real values. Before this fix the wrapper requested only
``fields=name,description`` and dropped every one of them, including on
intact_get_interaction_details, the tool named for the complete record.

Each entry below is a field present in the live EBI Search answer, with the
reason it belongs in the wrapper output. Restoring the old
``fields=name,description`` request turns this guard red.
"""

from unittest.mock import MagicMock

from tooluniverse.intact_tool import IntActRESTTool


# field in wrapper output -> (EBI Search source field, why it is core)
EXPECTED_FIELDS = {
    "molecule_a": ("molecule_a", "first participant's molecule name"),
    "molecule_b": ("molecule_b", "second participant's molecule name"),
    "accession_a": ("accession_a", "first participant's accession (e.g. UniProt)"),
    "accession_b": ("accession_b", "second participant's accession"),
    "species_a": ("species_label_a", "host organism of the first participant"),
    "species_b": ("species_label_b", "host organism of the second participant"),
    "gene_names": ("gene_name", "gene names of the participants"),
    "confidence_value": ("confidence_value", "IntAct confidence / MI score"),
    "pubmed_ids": ("PUBMED", "supporting publications (PubMed IDs)"),
    "intact_link": ("intact_link", "resolvable IntAct query for the interaction"),
}


def _live_shaped_response():
    """One entry shaped like the live EBI Search answer for P04637."""
    response = MagicMock()
    response.json.return_value = {
        "hitCount": 1,
        "entries": [
            {
                "id": "EBI-366083-EBI-304008",
                "source": "intact-interactions",
                "fields": {
                    "name": ["TP53-PML"],
                    "description": ["Cellular tumor antigen p53", "Protein PML"],
                    "molecule_a": ["TP53"],
                    "molecule_b": ["PML"],
                    "accession_a": ["P04637"],
                    "accession_b": ["P29590-5"],
                    "gene_name": ["TP53", "PML"],
                    "confidence_value": ["0.49089622"],
                    "species_label_a": ["Homo sapiens"],
                    "species_label_b": ["Homo sapiens"],
                    "PUBMED": ["12915590", "12006491"],
                    "intact_link": ["id:P04637 AND id:P29590-5"],
                },
            }
        ],
    }
    response.url = "https://example.test/intact"
    return response


def test_fields_request_asks_for_the_core_interaction_fields():
    tool = IntActRESTTool({"name": "intact_get_interactions", "fields": {}})
    tool.session.get = MagicMock(return_value=_live_shaped_response())

    tool._use_ebi_search({"identifier": "P04637", "size": 1}, "intact_get_interactions")

    requested = tool.session.get.call_args.kwargs["params"]["fields"]
    for _, (source_field, reason) in EXPECTED_FIELDS.items():
        assert source_field in requested, f"must request {source_field} ({reason})"


def test_interaction_entry_surfaces_every_core_field():
    tool = IntActRESTTool({"name": "intact_get_interactions", "fields": {}})
    tool.session.get = MagicMock(return_value=_live_shaped_response())

    result = tool._use_ebi_search(
        {"identifier": "P04637", "size": 1}, "intact_get_interactions"
    )
    row = result["data"][0]

    for out_field, (_, reason) in EXPECTED_FIELDS.items():
        assert out_field in row, f"dropped {out_field} ({reason})"

    assert row["accession_a"] == "P04637"
    assert row["accession_b"] == "P29590-5"
    assert row["confidence_value"] == "0.49089622"
    assert row["pubmed_ids"] == ["12915590", "12006491"]
    assert row["species_a"] == "Homo sapiens"


def test_interaction_details_record_carries_participants_and_publications():
    """intact_get_interaction_details is named for the complete record."""
    tool = IntActRESTTool({"name": "intact_get_interaction_details", "fields": {}})
    tool.session.get = MagicMock(return_value=_live_shaped_response())

    result = tool._use_ebi_search(
        {"interaction_id": "EBI-366083-EBI-304008"},
        "intact_get_interaction_details",
    )
    record = result["data"]

    assert record["accession_a"] and record["accession_b"], "participants dropped"
    assert record["pubmed_ids"], "publications dropped"
    assert record["confidence_value"], "confidence score dropped"
